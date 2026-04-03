"""
Extrator de texto de PDFs do Diário Oficial.

Pipeline de extração em 3 tiers:
  1. pdfplumber / PyPDF2 (texto nativo)
  2. OCR local via Tesseract (gratuito, se instalado)
  3. OCR via Claude Vision (multimodal, pago — último recurso)

O Tier 2 (Tesseract) reduz drasticamente o custo ao evitar chamadas
ao Claude Vision para PDFs escaneados simples (maioria dos DOs municipais).
"""
import base64
import io
import logging
import re
from pathlib import Path

import pdfplumber

logger = logging.getLogger(__name__)

# Regex para detectar linhas com caracteres duplicados (header decorativo)
_RE_CHARS_DUPLICADOS = re.compile(r'(.)\1{2,}')  # 3+ repetições consecutivas

# Limiar: se extraiu menos que isso, provavelmente é PDF escaneado
_MIN_CHARS_POR_PAGINA = 30

# Confiança mínima do OCR local para aceitar sem escalar pro Vision
_OCR_LOCAL_CONFIANCA_MIN = 0.4  # 40% das palavras reconhecíveis


def _tesseract_disponivel() -> bool:
    """Verifica se Tesseract OCR está instalado e acessível."""
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


_TEM_TESSERACT = _tesseract_disponivel()


class PDFExtractor:
    """Extrai texto de arquivos PDF do Diário Oficial."""

    def extrair_texto(self, pdf_path: Path) -> dict:
        """
        Extrai texto de um PDF.

        Retorna:
            {
                "texto_completo": str,
                "paginas": [{"numero": int, "texto": str}, ...],
                "num_paginas": int,
                "metadados": dict,
            }
        """
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF não encontrado: {pdf_path}")

        logger.info(f"Extraindo texto de: {pdf_path.name}")

        resultado = None
        try:
            resultado = self._extrair_com_pdfplumber(pdf_path)
        except Exception as e:
            logger.warning(f"pdfplumber falhou: {e}. Tentando PyPDF2...")
            try:
                resultado = self._extrair_com_pypdf2(pdf_path)
            except Exception as e2:
                logger.error(f"Ambos os métodos falharam para {pdf_path}: {e2}")

        # Se extraiu pouco texto, provavelmente é PDF escaneado → pipeline OCR
        texto = resultado["texto_completo"] if resultado else ""
        n_pags = resultado["num_paginas"] if resultado else 0
        if n_pags > 0 and len(texto.strip()) < _MIN_CHARS_POR_PAGINA * n_pags:
            logger.info(
                f"Texto insuficiente ({len(texto.strip())} chars para {n_pags} pags). "
                f"Iniciando pipeline OCR..."
            )

            # Tier 2: OCR local via Tesseract (gratuito)
            if _TEM_TESSERACT:
                ocr_local = self._ocr_local(pdf_path)
                if ocr_local:
                    confianca = ocr_local.get("_ocr_confianca", 0)
                    chars_ocr = len(ocr_local["texto_completo"].strip())
                    logger.info(
                        f"OCR local: {chars_ocr} chars, confiança {confianca:.0%}"
                    )
                    if confianca >= _OCR_LOCAL_CONFIANCA_MIN and chars_ocr > len(texto.strip()):
                        logger.info("OCR local suficiente — usando Tesseract (custo zero)")
                        return ocr_local
                    else:
                        logger.info(
                            f"OCR local com confiança baixa ({confianca:.0%}) — "
                            f"escalando para Claude Vision"
                        )
            else:
                logger.info("Tesseract não disponível — escalando para Claude Vision")

            # Tier 3: OCR via Claude Vision (pago — último recurso)
            ocr_result = self._ocr_via_claude(pdf_path)
            if ocr_result and len(ocr_result["texto_completo"].strip()) > len(texto.strip()):
                logger.info("OCR via Claude extraiu mais texto — usando resultado do OCR")
                return ocr_result

        if resultado:
            return resultado

        return {
            "texto_completo": "",
            "paginas": [],
            "num_paginas": 0,
            "metadados": {},
            "erro": "Extração falhou",
        }

    def _extrair_com_pdfplumber(self, pdf_path: Path) -> dict:
        """Extração via pdfplumber (melhor para tabelas e layout)."""
        paginas = []
        textos = []

        with pdfplumber.open(pdf_path) as pdf:
            metadados = pdf.metadata or {}

            for i, page in enumerate(pdf.pages, start=1):
                texto = self._extrair_pagina_colunas(page)

                # Se não extraiu texto, tenta extrair tabelas
                if not texto.strip():
                    tables = page.extract_tables()
                    if tables:
                        linhas = []
                        for table in tables:
                            for row in table:
                                cells = [c or "" for c in row]
                                linhas.append(" | ".join(cells))
                        texto = "\n".join(linhas)

                paginas.append({"numero": i, "texto": texto})
                textos.append(texto)

        texto_completo = "\n\n---\n\n".join(textos)

        resultado = {
            "texto_completo": texto_completo,
            "paginas": paginas,
            "num_paginas": len(paginas),
            "metadados": dict(metadados),
        }

        chars = len(texto_completo)
        logger.info(
            f"Extraídas {len(paginas)} páginas, {chars} caracteres"
        )

        if chars < 100 and len(paginas) > 0:
            logger.warning(
                "Pouco texto extraído - PDF pode ser escaneado (imagem). "
                "Considere adicionar OCR (pytesseract) para melhores resultados."
            )

        return resultado

    @staticmethod
    def _tem_duas_colunas(page) -> bool:
        """Detecta se a página tem layout de 2 colunas.

        Usa a distribuição de palavras em relação ao ponto médio da página.
        Páginas com tabelas full-width têm muitas palavras cruzando o meio.
        """
        words = page.extract_words()
        if len(words) < 10:
            return False
        mid = page.width / 2
        esq = sum(1 for w in words if w["x1"] < mid)
        dir_ = sum(1 for w in words if w["x0"] > mid)
        cross = sum(1 for w in words if w["x0"] < mid and w["x1"] > mid)
        total = len(words)
        # Muitas palavras cruzando o meio = tabelas/conteúdo full-width
        if cross > total * 0.03:
            return False
        # Ambos os lados precisam ter pelo menos 15% das palavras
        return esq > total * 0.15 and dir_ > total * 0.15

    @staticmethod
    def _limpar_header_duplicado(texto: str) -> str:
        """Remove linhas com caracteres duplicados (headers decorativos de PDFs do DO).

        Ex: 'EEddiiççããoo nnºº 11779900' → removido
        """
        linhas = texto.split("\n")
        limpas = []
        for linha in linhas:
            # Contar pares de chars idênticos consecutivos
            pares = sum(1 for a, b in zip(linha, linha[1:]) if a == b and a.isalpha())
            # Se mais de 40% dos chars alfanuméricos são pares duplicados, é header
            alfa = sum(1 for c in linha if c.isalpha())
            if alfa > 4 and pares > alfa * 0.4:
                continue
            limpas.append(linha)
        return "\n".join(limpas)

    def _extrair_pagina_colunas(self, page) -> str:
        """Extrai texto de uma página, detectando e respeitando layout de 2 colunas.

        DOs municipais brasileiros tipicamente usam 2 colunas em páginas A4 (595px).
        O extract_text() padrão lê linearmente da esquerda pra direita, misturando
        texto de colunas adjacentes. Este método detecta colunas e extrai separadamente.
        """
        if not self._tem_duas_colunas(page):
            return page.extract_text() or ""

        mid = page.width / 2
        left = page.crop((0, 0, mid, page.height))
        right = page.crop((mid, 0, page.width, page.height))

        texto_esq = left.extract_text() or ""
        texto_dir = right.extract_text() or ""

        # Limpar headers decorativos com caracteres duplicados
        texto_esq = self._limpar_header_duplicado(texto_esq)
        texto_dir = self._limpar_header_duplicado(texto_dir)

        return texto_esq.strip() + "\n\n" + texto_dir.strip()

    def _extrair_com_pypdf2(self, pdf_path: Path) -> dict:
        """Fallback: extração via PyPDF2."""
        from PyPDF2 import PdfReader

        reader = PdfReader(str(pdf_path))
        paginas = []
        textos = []

        for i, page in enumerate(reader.pages, start=1):
            texto = page.extract_text() or ""
            paginas.append({"numero": i, "texto": texto})
            textos.append(texto)

        return {
            "texto_completo": "\n\n---\n\n".join(textos),
            "paginas": paginas,
            "num_paginas": len(paginas),
            "metadados": dict(reader.metadata or {}),
        }

    def _ocr_local(self, pdf_path: Path, max_paginas: int = 30) -> dict:
        """OCR local via Tesseract (Tier 2). Gratuito, funciona offline.

        Renderiza cada página como imagem e aplica Tesseract.
        Retorna resultado com métrica de confiança para decidir se escala.
        """
        try:
            import pytesseract
            from PIL import Image
        except ImportError:
            return None

        logger.info(f"OCR local (Tesseract) para: {pdf_path.name}")

        paginas = []
        textos = []
        confiancas = []

        try:
            with pdfplumber.open(pdf_path) as pdf:
                metadados = pdf.metadata or {}
                n_pages = min(len(pdf.pages), max_paginas)

                for i, page in enumerate(pdf.pages[:n_pages]):
                    # Renderiza página como imagem
                    img = page.to_image(resolution=200)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    pil_img = Image.open(io.BytesIO(buf.getvalue()))

                    # OCR com Tesseract (português + inglês)
                    try:
                        texto = pytesseract.image_to_string(
                            pil_img, lang="por+eng", config="--psm 6"
                        )
                    except Exception:
                        # Fallback sem lang específica
                        texto = pytesseract.image_to_string(pil_img, config="--psm 6")

                    # Métrica de confiança: dados do Tesseract
                    try:
                        data = pytesseract.image_to_data(
                            pil_img, output_type=pytesseract.Output.DICT
                        )
                        confs = [int(c) for c in data["conf"] if int(c) > 0]
                        if confs:
                            confiancas.append(sum(confs) / len(confs) / 100.0)
                    except Exception:
                        pass

                    paginas.append({"numero": i + 1, "texto": texto})
                    textos.append(texto)

            texto_completo = "\n\n---\n\n".join(textos)
            confianca_media = sum(confiancas) / len(confiancas) if confiancas else 0

            return {
                "texto_completo": texto_completo,
                "paginas": paginas,
                "num_paginas": len(paginas),
                "metadados": dict(metadados),
                "_ocr": True,
                "_ocr_metodo": "tesseract",
                "_ocr_confianca": confianca_media,
            }

        except Exception as e:
            logger.warning(f"OCR local falhou: {e}")
            return None

    def _ocr_via_claude(self, pdf_path: Path, max_paginas: int = 10) -> dict:
        """OCR de PDF escaneado usando Claude Vision (multimodal).

        Renderiza cada página como imagem e envia ao Claude para transcrição.
        Mais lento e custa tokens, mas funciona sem Tesseract/poppler.
        Limita a 10 páginas e redimensiona para caber no limite da API.
        """
        from config import ANTHROPIC_API_KEY, CLAUDE_MODEL
        import anthropic
        from PIL import Image

        if not ANTHROPIC_API_KEY:
            logger.warning("OCR via Claude requer ANTHROPIC_API_KEY")
            return None

        logger.info(f"OCR via Claude Vision para: {pdf_path.name}")

        paginas = []
        textos = []
        images_b64 = []

        with pdfplumber.open(pdf_path) as pdf:
            metadados = pdf.metadata or {}
            n_pages = min(len(pdf.pages), max_paginas)

            for i, page in enumerate(pdf.pages[:n_pages]):
                img = page.to_image(resolution=150)
                buf = io.BytesIO()
                img.save(buf, format="PNG")

                # Redimensiona se exceder 1568px (limite seguro para multi-imagem)
                pil_img = Image.open(io.BytesIO(buf.getvalue()))
                max_dim = 1568
                if pil_img.width > max_dim or pil_img.height > max_dim:
                    ratio = min(max_dim / pil_img.width, max_dim / pil_img.height)
                    new_size = (int(pil_img.width * ratio), int(pil_img.height * ratio))
                    pil_img = pil_img.resize(new_size, Image.LANCZOS)
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")

                b64 = base64.standard_b64encode(buf.getvalue()).decode("utf-8")
                images_b64.append((i + 1, b64))

        if not images_b64:
            return None

        # Monta mensagem multimodal: todas as páginas de uma vez (até o limite)
        content = []
        for page_num, b64 in images_b64:
            content.append({
                "type": "text",
                "text": f"--- PÁGINA {page_num} ---",
            })
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": b64,
                },
            })

        content.append({
            "type": "text",
            "text": (
                "Transcreva o texto completo de todas as páginas acima. "
                "Mantenha a formatação original o máximo possível. "
                "Se houver tabelas, preserve a estrutura. "
                "Retorne APENAS o texto transcrito, sem comentários."
            ),
        })

        try:
            client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
            response = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=8192,
                messages=[{"role": "user", "content": content}],
            )
            texto_ocr = response.content[0].text.strip()
            tokens_in = response.usage.input_tokens
            tokens_out = response.usage.output_tokens
            logger.info(
                f"OCR Claude: {len(texto_ocr)} chars, "
                f"{tokens_in} tokens in, {tokens_out} tokens out"
            )

            # Divide por marcadores de página se possível
            for i in range(1, len(images_b64) + 1):
                marker = f"--- PÁGINA {i} ---"
                # O Claude pode ou não repetir os marcadores
                paginas.append({"numero": i, "texto": ""})

            return {
                "texto_completo": texto_ocr,
                "paginas": [{"numero": i + 1, "texto": ""} for i in range(len(images_b64))],
                "num_paginas": len(images_b64),
                "metadados": dict(metadados),
                "_ocr": True,
                "_tokens_input": tokens_in,
                "_tokens_output": tokens_out,
            }

        except Exception as e:
            logger.error(f"OCR via Claude falhou: {e}")
            return None

    def extrair_multiplos(self, pdf_paths: list[Path]) -> list[dict]:
        """Extrai texto de múltiplos PDFs."""
        resultados = []
        for path in pdf_paths:
            try:
                resultado = self.extrair_texto(path)
                resultado["arquivo"] = str(path)
                resultados.append(resultado)
            except Exception as e:
                logger.error(f"Erro ao extrair {path}: {e}")
                resultados.append({
                    "arquivo": str(path),
                    "texto_completo": "",
                    "paginas": [],
                    "num_paginas": 0,
                    "erro": str(e),
                })
        return resultados


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Uso: python extractor.py <caminho_do_pdf>")
        sys.exit(1)

    extractor = PDFExtractor()
    resultado = extractor.extrair_texto(Path(sys.argv[1]))
    print(f"\nPáginas: {resultado['num_paginas']}")
    print(f"Caracteres: {len(resultado['texto_completo'])}")
    print(f"\nPrimeiros 500 caracteres:")
    print(resultado["texto_completo"][:500])
