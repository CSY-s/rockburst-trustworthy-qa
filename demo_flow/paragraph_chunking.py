"""Paragraph-first chunks; oversized paragraphs split at sentence boundaries."""
import hashlib
import re
VERSION='paragraph-sentences-v1'
MAX_CHARS=1100

def split_paragraph(paragraph,limit=MAX_CHARS):
    paragraph=paragraph.strip()
    if not paragraph:return []
    if len(paragraph)<=limit:return [paragraph]
    sentences=re.split(r'(?<=[。！？；])|(?<=[.!?;])\s+(?=[A-Z0-9“"\u4e00-\u9fff])',paragraph)
    parts=[];current=''
    for sentence in sentences:
        if not sentence.strip():continue
        if current and len(current)+len(sentence)>limit:parts.append(current.strip());current=''
        # An exceptionally long sentence is preserved rather than cut mid-sentence.
        current+=sentence
        if len(current)>limit:parts.append(current.strip());current=''
    if current.strip():parts.append(current.strip())
    return parts

def text_chunks(text):
    return [part for paragraph in re.split(r'\n\s*\n',text.replace('\r\n','\n')) for part in split_paragraph(paragraph)]

def records(sid,filename,content):
    from tunnel_qa.data.parsers import parse_document
    if filename.lower().endswith('.pdf'):
        import pymupdf
        from tunnel_qa.data.pdf_layout import extract_page_text
        with pymupdf.open(stream=content,filetype='pdf') as pdf:
            pages=[]
            for i,page in enumerate(pdf):
                # Reconstruct reading order first: PDF text blocks may be individual glyphs.
                lines=extract_page_text(page).splitlines();paragraphs=[];current=[]
                for line in lines:
                    if not line.strip():
                        if current:paragraphs.append('\n'.join(current));current=[]
                        continue
                    heading=bool(re.match(r'^\s*(?:\d{1,2}(?:\.\d+)*\s+(?=[A-Za-z\u4e00-\u9fff])|[（(]\d+[)）]|Abstract\b|References\b)',line))
                    if heading and current:paragraphs.append('\n'.join(current));current=[]
                    current.append(line)
                    if re.search(r'[。！？.!?][”"）)]?\s*$',line):paragraphs.append('\n'.join(current));current=[]
                if current:paragraphs.append('\n'.join(current))
                pages.append((i+1,'\n\n'.join(paragraphs)))
    else:
        text,_=parse_document(filename,content);pages=[(None,text)]
    result=[]
    for page,text in pages:
        for n,part in enumerate(text_chunks(text),1):
            digest=hashlib.sha256(part.encode()).hexdigest()[:12]
            result.append((f'{sid}-para-{page or 0}-{n}-{digest}',sid,part,page,f'{"PDF物理第"+str(page)+"页；" if page else ""}段落片段{n}；{VERSION}'+('；超长单句保留' if len(part)>MAX_CHARS else '')))
    return result
