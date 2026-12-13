"""Lossless model-readable dictionary/field-table encoding for long grading records.
No external decoder, compressed binary blobs, copied-over legal contexts, or excerpts.
Reference expansion and exact restoration are verified before transmission.
"""
import json
from collections import Counter
FMT='exact-record-tables-4-v1'
LEGEND=('The rubric criteria remain inline. document.record is in original event order. A ["#row",i,...values] has the field names in columns[i], in that order. ["#ref",i] means exactly values[i], recursively expanded. ["#json",style,value] is the original JSON-valued text represented structurally with exactly those values and the specified whitespace/escape convention; it is text from the original record, not new evidence. ["#list",...items] quotes an ordinary array starting with a reserved marker. Keep earlier $text_ref/$text_parts semantics from document.text_encoding if present. Cite actual event IDs or exact artifact paths, never table or dictionary indices.')
TAGS=('#row','#ref','#list','#json')
STYLES=[(ascii,compact,sort) for ascii in (False,True) for compact in (False,True) for sort in (False,True)]
def js(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def render(x,i):
    ascii,compact,sort=STYLES[i]
    return json.dumps(x,ensure_ascii=ascii,sort_keys=sort,separators=(',',':') if compact else (', ',': '),allow_nan=False)
def pack(p):
    before=js(p)
    if len(before)<840000:return p
    shapes=[];lookup={}
    def encode(x):
        if isinstance(x,dict):
            shape=tuple(x)
            if shape not in lookup:lookup[shape]=len(shapes);shapes.append(list(shape))
            return ['#row',lookup[shape],*[encode(y) for y in x.values()]]
        if isinstance(x,list):
            a=[encode(v) for v in x]
            return ['#list',*a] if a and isinstance(a[0],str) and a[0] in TAGS else a
        if isinstance(x,str) and len(x)>=55 and x[0] in '[{':
            try:
                y=json.loads(x);style=next((i for i in range(len(STYLES)) if render(y,i)==x),None)
                if style is not None:return ['#json',style,encode(y)]
            except (ValueError,TypeError,RecursionError):pass
        return x
    # A packet shares complete values independent of their occurrence in text/metadata.
    # Children first: all back-references point to already recorded entries.
    doc={k:encode(v) for k,v in p.items() if k!='criteria'}
    cnt=Counter()
    def visit(x):
        if isinstance(x,list):
            for y in x:visit(y)
        if isinstance(x,(list,str)):
            key=js(x)
            if len(key)>=35:cnt[key]+=1
    for x in doc.values():visit(x)
    vals=[];ref={}
    def refs(x):
        key=js(x) if isinstance(x,(list,str)) else ''
        if cnt.get(key,0)>1 and key in ref:return ['#ref',ref[key]]
        value=[refs(y) for y in x] if isinstance(x,list) else x
        if cnt.get(key,0)>1:
            ref[key]=len(vals);vals.append(value);return ['#ref',ref[key]]
        return value
    doc={k:refs(v) for k,v in doc.items()};doc['criteria']=p['criteria']
    out={'record_table_codec':FMT,'legend':LEGEND,'json_style_ascii_compact_sort':STYLES,'columns':shapes,'values':vals,'document':doc}
    wire=js(out)
    if len(wire)>=len(before):return p
    if js(unpack(json.loads(wire)))!=before:raise ValueError('ordered lossless grading-input round-trip failed')
    return out
def unpack(o):
    if o.get('record_table_codec')!=FMT:return o
    seq=o['columns'];vals=o['values']
    def decode(x,quoted=False):
        if not isinstance(x,list):return x
        tag=x[0] if x and not quoted and isinstance(x[0],str) else ''
        if tag=='#ref':return decode(vals[x[1]])
        if tag=='#json':return render(decode(x[2]),x[1])
        if tag=='#row':
            keys=seq[x[1]]
            if len(keys)!=len(x)-2:raise ValueError('bad field table')
            return dict(zip(keys,[decode(v) for v in x[2:]]))
        if tag=='#list':return [decode(v) for v in x[1:]]
        return [decode(v) for v in x]
    return {k:v if k=='criteria' else decode(v) for k,v in o['document'].items()}
