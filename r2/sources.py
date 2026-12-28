"""Open WebUI 8f8ff29b, backend/open_webui/utils/middleware.py.
Original citation numbering and adapted full-text source formatter.
Copyright (c) 2023- Open WebUI Inc. See OPEN-WEBUI-LICENSE.txt.
"""
import html
from hashlib import sha256

from .turn import Blocked

PARAGRAPH_IDS_KEY = ''


def get_citation_ids(source: dict, source_ids: dict) -> list[int]:
    """
    Number a source's documents for citation and save the numbers with it.

    source_ids holds the numbers the chat has used so far, so a document keeps its
    number across turns and a new one takes the next. A number saved earlier wins:
    it is the one the model was shown. It also holds the paragraph numbers each
    document was given, so a paragraph number is never given to two different paragraphs in a chat.
    """
    saved_ids = source.get('citation_ids')
    saved_ids = saved_ids if isinstance(saved_ids, list) else []
    citation_ids = []
    for index, (_, meta) in enumerate(zip(source.get('document', []), source.get('metadata', []))):
        source_id = meta.get('source') or source.get('source', {}).get('id') or 'N/A'
        saved_id = saved_ids[index] if index < len(saved_ids) else None
        if type(saved_id) is int and saved_id > 0:
            source_ids[source_id] = saved_id
        elif source_id not in source_ids:
            source_ids[source_id] = max((n for n in source_ids.values() if type(n) is int), default=0) + 1
        citation_ids.append(source_ids[source_id])
    source['citation_ids'] = citation_ids

    numbered_docs = source_ids.setdefault(PARAGRAPH_IDS_KEY, {})
    for citation_id, doc, doc_paragraphs in zip(
        citation_ids, source.get('document', []), source.get('paragraphs') or []
    ):
        doc_numbered = [
            (paragraph['id'], paragraph.get('start'), paragraph.get('end'))
            for paragraph in doc_paragraphs or []
            if isinstance(paragraph, dict) and type(paragraph.get('id')) is int
        ]
        if doc_numbered and isinstance(doc, str):
            numbered_docs.setdefault(citation_id, {})[doc] = doc_numbered
    return citation_ids


def get_source_context(sources, source_ids):
    # Whole documents only. Escape file data, omit paths and never insert paragraph labels.
    for source in sources:
        get_citation_ids(source, source_ids)
    parts = []
    for source in sources:
        name = html.escape(source['source']['name'], quote=True)
        for doc, citation_id in zip(source['document'], source['citation_ids'], strict=True):
            parts.append(f'<source id="{citation_id}" name="{name}" resource-type="file">'
                         f'{html.escape(doc, quote=False)}</source>\n')
    return ''.join(parts)


def attach_sources(history):
    """Operate on the engine's private request copy. Never edit the saved transcript."""
    source_ids = {}
    latest = ()
    for message in history:
        files = message.pop('files', [])
        if not isinstance(files, list) or (files and message.get('role') != 'user'):
            raise Blocked('invalid attachment list')
        sources = []
        for file in files:
            if not isinstance(file, dict) or set(file) != {'name', 'text'}:
                raise Blocked('expected a text attachment')
            name, text = file['name'], file['text']
            if (not isinstance(name, str) or not name.strip() or any(c in name for c in '/\\\r\n\x00')
                    or not isinstance(text, str) or not text.strip() or '\x00' in text):
                raise Blocked('invalid attachment text or filename')
            key = sha256((name + '\0' + text).encode()).hexdigest()
            sources.append({'source': {'id': key, 'name': name}, 'document': [text], 'metadata': [{}]})
        if sources:
            context = get_source_context(sources, source_ids)
            message['content'] += '\n\n<attached_files>\n' + context + '</attached_files>'
        if message is history[-1]:
            latest = tuple(f['text'].encode() for f in files)
    return latest
