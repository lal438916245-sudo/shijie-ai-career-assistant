"""Bounded local extraction and source-preserving chunks for personal documents."""
from io import BytesIO
from pathlib import PurePath
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 120000
MAX_CHUNKS = 400
EXTENSIONS = {'.txt', '.md', '.pdf', '.docx'}


class KnowledgeError(ValueError):
    pass


def filename(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 180:
        raise KnowledgeError('请选择有效文件。')
    if '/' in value or '\\' in value or any(ord(ch) < 32 for ch in value):
        raise KnowledgeError('文件名不能包含目录或控制字符。')
    suffix = PurePath(value).suffix.lower()
    if suffix not in EXTENSIONS:
        raise KnowledgeError('支持 TXT、Markdown、DOCX 和文字型 PDF。')
    return value.strip(), suffix


def normalize(text):
    text = unicodedata.normalize('NFC', text).replace('\r\n', '\n').replace('\r', '\n')
    text = ''.join(ch for ch in text if ch in '\n\t' or ord(ch) >= 32)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(line.rstrip() for line in text.split('\n'))).strip()


def extract(name, raw):
    _, suffix = filename(name)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_FILE_BYTES:
        raise KnowledgeError('单个文件须大于0且不超过8 MB。')
    warnings = []
    if suffix in ('.txt', '.md'):
        text = None
        for encoding in ('utf-8-sig', 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8', 'gb18030'):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeError:
                pass
        if text is None or '\0' in text or sum(ord(ch) < 32 and ch not in '\n\r\t' for ch in text) > max(2, len(text) // 100):
            raise KnowledgeError('无法识别文本编码，请转为 UTF-8 文本后重新上传。')
        sections = [{'text': normalize(text), 'unit': 'line', 'number': 1}]
    elif suffix == '.docx':
        try:
            with zipfile.ZipFile(BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 25 * 1024 * 1024:
                    raise KnowledgeError('DOCX 解压后的内容过大，请精简资料。')
                xml = archive.read('word/document.xml')
                if len(xml) > 8 * 1024 * 1024 or b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                    raise KnowledgeError('DOCX 正文格式不受支持。')
                tree = ET.fromstring(xml)
            ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            paragraphs = []
            for paragraph in tree.iter(ns + 'p'):
                parts = []
                for item in paragraph.iter():
                    if item.tag == ns + 't': parts.append(item.text or '')
                    elif item.tag == ns + 'tab': parts.append('\t')
                    elif item.tag == ns + 'br': parts.append(' ')
                paragraphs.append(normalize(''.join(parts)))
            sections = [{'text': '\n'.join(paragraphs).strip(), 'unit': 'paragraph', 'number': 1}]
        except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError, RuntimeError) as exc:
            raise KnowledgeError('DOCX 无法解析，请确认文件完整且未加密。') from exc
    else:
        try:
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(raw), strict=False)
            if reader.is_encrypted:
                raise KnowledgeError('PDF 已加密，请上传可读取的副本。')
            if len(reader.pages) > 100:
                raise KnowledgeError('PDF 最多100页，请按章节拆分上传。')
            sections, empty = [], []
            total = 0
            for number, page in enumerate(reader.pages, 1):
                stream = page.get_contents()
                if stream is not None and len(stream.get_data()) > 8 * 1024 * 1024:
                    raise KnowledgeError('PDF 单页内容过大，请重新导出文字版。')
                text = normalize(page.extract_text() or '')
                total += len(text)
                if total > MAX_TEXT_CHARS:
                    raise KnowledgeError('资料正文超过12万字，请按章节拆分。')
                if text: sections.append({'text': text, 'unit': 'page', 'number': number})
                else: empty.append(number)
            if empty:
                warnings.append(f'有{len(empty)}页未提取到文字；扫描图片需先做OCR。')
        except KnowledgeError:
            raise
        except ImportError as exc:
            raise KnowledgeError('PDF 解析组件未安装，请使用完整运行包。') from exc
        except Exception as exc:
            raise KnowledgeError('PDF 无法解析，请重新导出文字型 PDF 后上传。') from exc
    count = sum(len(section['text']) for section in sections)
    if not count:
        raise KnowledgeError('没有可提取的正文。扫描件请先做OCR，也可以粘贴识别后的文字。')
    if count > MAX_TEXT_CHARS:
        raise KnowledgeError('资料正文超过12万字，请按章节拆分。')
    return sections, warnings


def split_sections(sections, size=400, overlap=60):
    chunks = []
    for section_index, section in enumerate(sections):
        text = section['text']
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):
                boundaries = [text.rfind(mark, start + size // 2, end) for mark in ('\n', '。', '；', '. ')]
                boundary = max(boundaries)
                if boundary >= 0: end = boundary + 1
            if text[start:end].strip():
                first = text[:start].count('\n') + 1
                last = text[:end].count('\n') + 1
                location = (f"第{section['number']}页" if section['unit'] == 'page' else
                            f'第{first}～{last}段' if section['unit'] == 'paragraph' else f'第{first}～{last}行')
                chunks.append({'text': text[start:end], 'section': section_index, 'start': start, 'end': end,
                               'location': location})
                if len(chunks) > MAX_CHUNKS:
                    raise KnowledgeError('资料分块超过400段，请拆分文件。')
            if end == len(text): break
            start = max(start + 1, end - overlap)
    return chunks
