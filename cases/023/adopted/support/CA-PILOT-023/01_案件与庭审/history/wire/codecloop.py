"""Encode one already-authorized native court input as self-contained, readable text.

No I/O or network. Source and wire are Python strings; round-trip comparison uses
exact UTF-8, including insertion order, JSON spacing, literal prefix/suffix and
embedded strings that are themselves serialized JSON. Receipts contain only
metrics, hashes and format metadata. No source material is selected or omitted.
"""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
import hashlib, json, re, zlib
LIMIT=1048576
FORMAT="court-loop-readable-input-1"
PLAIN="court-loop-compact-json-1"
class SizeLimit(ValueError):
    code="input_irreducible"
    def __init__(self,details):
        self.details=details
        super().__init__("Complete authorized input still exceeds the permitted text length: "+dump(details))
def dump(v):return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def digest(s):return hashlib.sha256(s.encode('utf-8')).hexdigest()
def metric(s):
    u16=len(s.encode('utf-16-le'))//2
    return dict(characters=len(s),utf16_units=u16,utf8_bytes=len(s.encode('utf-8')))
def fits(s,n):return len(s)<=n and (s.isascii() or len(s.encode('utf-16-le'))//2<=n)
def load(s):
    def obj(pairs):
        d=dict(pairs)
        if len(d)!=len(pairs):raise ValueError('duplicate JSON key')
        return d
    def invalid(x):raise ValueError('nonfinite number')
    return json.loads(s,object_pairs_hook=obj,parse_constant=invalid)
GUIDE=("Exact ordered notation for the complete original input; references never authorize a fact, "
       "supply an action, or count as citations. Ordinary JSON is unchanged. The five marker strings given in "
       "tags do not occur as original literal values. Only arrays beginning with one of the tags have special meaning. "
       "At any position, [value_tag,i] means the whole shared value values[i]. "
       "[row_tag,i,a,b,...] is an object whose original keys in order are columns[i] and corresponding values are a,b,... . "
       "[text_tag,...] is a *single string*: concatenate its literal string pieces and the verbatim passages[number] "
       "for integer pieces, with no separators. [list_tag,...] is one original array: each integer part inserts "
       "the complete element sequence in groups[number], each array part inserts its elements in order. "
       "[json_string_tag,i,value] is one original textual JSON field (render the expanded value in the style in styles[i]). "
       "Expand containers recursively. "
       "All indices are zero based. The original packet is under record. Read every item in its own original row, "
       "speaker, audience, stage and sequence. When citations are requested, use the actual source ID or exact "
       "work-product path, NEVER one of these representation indices or an input-compression token. "
       "Nested native $text_ref/$text_parts refer to the original packet's text_library after expansion.")
def tags_for(strings):
    base='~'
    while any(base+k in strings for k in ('v','r','t','l','j')):base+='~'
    return [base+k for k in ('v','r','t','l','j')]

STYLES=('compact_unicode','spaced_unicode','indent2_unicode','compact_escaped','spaced_escaped','indent2_escaped')
def json_style(v,j):
    n=j%3
    return json.dumps(v,ensure_ascii=j>=3,allow_nan=False,
                      **({'separators':(',',':')} if n==0 else {'indent':2} if n==2 else {}))
@lru_cache(maxsize=100000)
def _crc(s):return zlib.crc32(s.encode('utf8'))
TOK=re.compile(r'\w+[^\w\s]*\s*|[^\w\s]+\s*|\s+',re.UNICODE)
def spans(s,mask):
    # Select content-dependent boundaries, so inserts need not displace an entire document.
    if len(s)<72:return [s]
    start=0
    blocks=[]
    for m in TOK.finditer(s):
        stop=m.end(); n=stop-start;w=m.group()
        if n>=36 and ('\n' in w or (_crc(w)&mask)==0 or n>=260):
            blocks.append(s[start:stop]);start=stop
    if start<len(s):blocks.append(s[start:])
    return blocks
class Store:
    def __init__(self,original):
        self.keys=[]; self.index={}; self.appear=Counter(); self.used_strings=set();self.str_ids={}
        self.root=self.intern(original);self.tags=tags_for(self.used_strings)
    def intern(self,x):
        t=type(x)
        if t is dict:k=('o',tuple((q,self.intern(z)) for q,z in x.items()))
        elif t is list:k=('a',tuple(self.intern(z) for z in x))
        elif t is str:
            if x in self.str_ids:
                i=self.str_ids[x];self.appear[i]+=1;return i
            self.used_strings.add(x)
            k=('s',x)
            # A text field that is itself exact serialized JSON can share the same
            # subtrees as its sibling strings. Do not normalize unrecognized formats.
            if 320<=len(x) and x[:1] in ('[','{') and x[-1:] in (']','}'):
                try:y=load(x)
                except (ValueError,RecursionError):y=None
                if type(y) in (dict,list):
                    for j in range(len(STYLES)):
                        if json_style(y,j)==x:
                            k=('j',(j,self.intern(y)));break
        elif t is bool:k=('b',x)
        elif t is int:k=('n',x)
        elif t is float:k=('f',dump(x))
        elif x is None:k=('null',None)
        else:raise ValueError('not JSON')
        if k not in self.index:
            self.index[k]=len(self.keys);self.keys.append(k)
        i=self.index[k];self.appear[i]+=1
        if t is str:self.str_ids[x]=i
        return i
    def pack(self,mask):
        keys=self.keys; vtag,rtag,ttag,ltag,jtag=self.tags
        # Shared-node definitions apply only where they save space. Count the use
        # of children in each emitted parent, not in repeated copies already shared.
        occurrences=Counter({self.root:1});shared=set();weights=[]
        def kids(k,data):
            return (v for _,v in data) if k=='o' else data if k=='a' else (data[1],) if k=='j' else ()
        for k,data in keys:
            if k=='s':w=len(data)+2
            elif k=='o':w=2+sum(len(key)+5+weights[v] for key,v in data)
            elif k=='a':w=2+sum(1+weights[v] for v in data)
            elif k=='j':w=7+weights[data[1]]
            else:w=4
            weights.append(min(10000000,w))
        for i in range(len(keys)-1,-1,-1):
            k,data=keys[i];cnt=occurrences[i]
            if not cnt:continue
            if cnt>1 and (cnt-1)*weights[i]>(cnt*14+12):
                shared.add(i);cnt=1
            for z in kids(k,data):occurrences[z]+=cnt
        share_ids={v:i for i,v in enumerate(sorted(shared))}
        colcnt=Counter()
        for i,(k,data) in enumerate(keys):
            if k=='o' and data:colcnt[tuple(s for s,_ in data)]+=1 if i in shared else occurrences[i]
        cols=[cols for cols,num in colcnt.items() if num>1 and (num-1)*sum(len(x)+3 for x in cols)>num*13+16]
        colidx={col:i for i,col in enumerate(cols)}
        # Identical spans are written exactly once in readable natural language.
        pieces={};counts=Counter()
        for i,(k,s) in enumerate(keys):
            if k!='s' or len(s)<72 or not occurrences[i]:continue
            p=spans(s,mask);pieces[i]=p
            counts.update(q for q in p if len(q)>=30)
        passages=[s for s,n in counts.items() if n>=2 and (n-1)*len(s)>n*7+15]
        ps={s:i for i,s in enumerate(passages)}
        # Shared array windows represent repeated prefixes/segments in evolving
        # intermediate records, without declaring absence or editing the chronology.
        runs={};gc=Counter()
        for i,(k,arr) in enumerate(keys):
            if k!='a' or len(arr)<12 or not occurrences[i]:continue
            seg=[];out=[]
            for a in arr:
                seg.append(a)
                if len(seg)>=6 and (a%8==0 or len(seg)>=24):
                    out.append(tuple(seg));seg=[]
            if seg:out.append(tuple(seg))
            runs[i]=out;gc.update(x for x in out if len(x)>=5)
        groups=[s for s,n in gc.items() if n>=2];gs={s:i for i,s in enumerate(groups)}
        def val(i,defi=False):
            if i in share_ids and not defi:return [vtag,share_ids[i]]
            k,d=keys[i]
            if k=='null':return None
            if k in ('b','n'):return d
            if k=='f':return float(d)
            if k=='s':
                chunks=pieces.get(i)
                if not chunks:return d
                parts=[];seen=False
                for s in chunks:
                    if s in ps:parts.append(ps[s]);seen=True
                    elif parts and type(parts[-1]) is str:parts[-1]+=s
                    else:parts.append(s)
                return [ttag,*parts] if seen and len(dump([ttag,*parts]))<len(dump(d)) else d
            if k=='j':return [jtag,d[0],val(d[1])]
            if k=='o':
                columns=tuple(s for s,_ in d)
                if columns in colidx:return [rtag,colidx[columns],*(val(child) for _,child in d)]
                return {key:val(child) for key,child in d}
            if k=='a':
                if i in runs and any(x in gs for x in runs[i]):
                    a=[ltag]
                    for seg in runs[i]:
                        if seg in gs:a.append(gs[seg])
                        elif len(a)>1 and type(a[-1]) is list:a[-1].extend(val(x) for x in seg)
                        else:a.append([val(x) for x in seg])
                    return a
                return [val(x) for x in d]
            raise ValueError(k)
        return dict(format=FORMAT,guide=GUIDE,tags=self.tags,styles=list(STYLES),columns=cols,passages=passages,
                    values=[val(i,True) for i in sorted(shared)],groups=[[val(i) for i in g] for g in groups],
                    record=val(self.root))

# Optional second view for very large tables: retain explicit source text, but avoid
# repeating cell/actor/schema/reference labels in every identical column and ID range.
TIGHT_GUIDE=("This is the same book; prefix P is the string in compact_view.prefix. "
    "A string P+decimal is shorthand for a values index; P+'T'+digits means the original object "
    "{\"$text_ref\":\"T<digits>\"}. An array starting P+'r'+decimal is a row of that column schema; "
    "P+'t', P+'a', P+'j' start the text, list and JSON-string notation described above. "
    "An array starting P+'p' is the native $text_parts array wrapped as its original one-key object. "
    "P+'S', schemaNumber, count, followed by column arrays: read each row across the columns at the same "
    "offset, binding every value to its OWN event. A column may be [P+'N', segments...]; each segment "
    "[count,value] repeats an identical cell; [count,prefix,digitWidth,firstInteger] gives successive "
    "zero-padded decimal source IDs starting at firstInteger. Order, actor, audience and provenance all stay intact.")
def compact_book(env,store):
    prefix='@'
    while any(t.startswith(prefix) for t in store.used_strings):prefix+='@'
    vtag,rtag,ttag,ltag,jtag=env['tags']
    def slots(cells):
        n=len(cells);out=[];i=0
        while i<n:
            v=cells[i];k=i+1
            m=re.fullmatch(r'([A-Za-z]+)([0-9]{2,})',v) if isinstance(v,str) else None
            if m is not None and len(m[2])<=80:
                start=m[1];digits=m[2];width=len(digits);v0=int(digits)
                while k<n and cells[k]==start+str(v0+k-i).zfill(width):k+=1
                if k-i>=4:
                    out.append([k-i,start,width,v0]);i=k;continue
            k=i+1
            # Comparison of JSON text distinguishes true and 1, or 0.0 and -0.0.
            val0=dump(v)
            while k<n and dump(cells[k])==val0:k+=1
            out.append([k-i,v]);i=k
        packed=[prefix+'N',*out]
        return packed if len(dump(packed))<len(dump(cells)) else cells
    def tighten(x):
        if type(x) is dict:
            if list(x)==['$text_ref'] and type(x['$text_ref']) is str and re.fullmatch(r'T[0-9]+',x['$text_ref']):return prefix+x['$text_ref']
            if list(x)==['$text_parts'] and type(x['$text_parts']) is list:return [prefix+'p',*(tighten(z) for z in x['$text_parts'])]
            return {k:tighten(v) for k,v in x.items()}
        if type(x) is not list:return x
        if len(x)==2 and x[0]==vtag and type(x[1]) is int:return prefix+str(x[1])
        if len(x)>=2 and x[0]==rtag and type(x[1]) is int:return [prefix+'r'+str(x[1]),*(tighten(v) for v in x[2:])]
        if x and type(x[0]) is str and x[0] in (ttag,ltag,jtag):
            tag={ttag:'t',ltag:'a',jtag:'j'}[x[0]]
            if tag=='t':return [prefix+'t',*x[1:]]  # literal fragments, never interpreted as references
            if tag=='a':
                # Literal parts within an encoded native list are containers, not encoded nodes.
                return [prefix+'a',*([tighten(v) for v in segment] if type(segment) is list else segment for segment in x[1:])]
            return [prefix+tag,*(tighten(v) for v in x[1:])]
        rows=[tighten(v) for v in x]
        if len(rows)>=5 and type(rows[0]) is list and rows[0] and type(rows[0][0]) is str and re.fullmatch(re.escape(prefix)+r'r[0-9]+',rows[0][0]):
            key=rows[0][0];width=len(rows[0])
            if all(type(row) is list and len(row)==width and row[0]==key for row in rows):
                schema=int(key[len(prefix)+1:]);columns=[slots([r[i] for r in rows]) for i in range(1,width)]
                cand=[prefix+'S',schema,len(rows),*columns]
                if len(dump(cand))<len(dump(rows)):return cand
        return rows
    # groups[i] denotes a literal element list, never a tagged *value*. Keep group boundaries.
    return {**env,'values':[tighten(x) for x in env['values']],
            'groups':[[tighten(z) for z in g] for g in env['groups']],'record':tighten(env['record']),
            'compact_view':{'prefix':prefix,'read':TIGHT_GUIDE}}
def expand_compact(env):
    m=env['compact_view'];prefix=m['prefix']
    if m.get('read')!=TIGHT_GUIDE or type(prefix) is not str or not re.fullmatch(r'@+',prefix):raise ValueError('unknown compact view')
    vtag,rtag,ttag,ltag,jtag=env['tags']
    def loosen(x):
        if type(x) is dict:return {k:loosen(v) for k,v in x.items()}
        if type(x) is str and x.startswith(prefix):
            id=x[len(prefix):]
            if re.fullmatch('[0-9]+',id):return [vtag,int(id)]
            if re.fullmatch('T[0-9]+',id):return {'$text_ref':id}
            raise ValueError('unknown compact reference')
        if type(x) is not list:return x
        if not x or type(x[0]) is not str or not x[0].startswith(prefix):return [loosen(v) for v in x]
        tag=x[0][len(prefix):]
        if re.fullmatch(r'r[0-9]+',tag):return [rtag,int(tag[1:]),*(loosen(y) for y in x[1:])]
        if tag=='t':return [ttag,*x[1:]]
        if tag=='a':return [ltag,*([loosen(v) for v in seg] if type(seg) is list else seg for seg in x[1:])]
        if tag=='j':return [jtag,*(loosen(y) for y in x[1:])]
        if tag=='p':return {'$text_parts':[loosen(y) for y in x[1:]]}
        if tag=='S':
            schema,n=x[1:3]
            if type(n) is not int or type(schema) is not int or n<1 or not 0<=schema<len(env['columns']) or len(x)-3!=len(env['columns'][schema]):raise ValueError('bad sheet width')
            cols=[]
            for c0 in x[3:]:
                if type(c0) is not list:raise ValueError('bad sheet column')
                if c0 and c0[0]==prefix+'N':
                    c=[]
                    for seg in c0[1:]:
                        if type(seg) is not list or len(seg) not in (2,4) or type(seg[0]) is not int or not 1<=seg[0]<=n-len(c):raise ValueError('bad repeated cells')
                        if len(seg)==2:c.extend([loosen(seg[1])]*seg[0])
                        else:
                            count,key,width,v0=seg
                            if type(key) is not str or type(width) is not int or type(v0) is not int or not 2<=width<=200:raise ValueError('invalid successive IDs')
                            c.extend(key+str(v0+offset).zfill(width) for offset in range(count))
                else:c=[loosen(v) for v in c0]
                if len(c)!=n:raise ValueError('bad column length')
                cols.append(c)
            return [[rtag,schema,*(col[k] for col in cols)] for k in range(n)]
        # A literal original array may naturally begin with a *reference to a full shared value*
        # (the previous layer represented this as [value_tag,index] inside this array).
        if re.fullmatch(r'(?:T)?[0-9]+',tag):return [loosen(v) for v in x]
        raise ValueError('unknown compact expression')
    return {k:([loosen(x) for x in v] if k=='values' else [[loosen(x) for x in g] for g in v] if k=='groups' else loosen(v) if k=='record' else v)
            for k,v in env.items() if k!='compact_view'}

def _expand_record(env):
    if 'compact_view' in env:env=expand_compact(env)
    if env.get('guide')!=GUIDE or env.get('styles')!=list(STYLES):raise ValueError('unknown representation')
    a,b,c,d,j=env['tags']
    def get(ls,i):
        if type(i) is not int or not 0<=i<len(ls):raise ValueError('out-of-range encoding index')
        return ls[i]
    @lru_cache(maxsize=None)
    def shared(i):return up(get(env['values'],i))
    @lru_cache(maxsize=None)
    def group(i):return tuple(up(x) for x in get(env['groups'],i))
    def up(v):
        if type(v) is dict:return {key:up(x) for key,x in v.items()}
        if type(v) is not list:return v
        if not v or type(v[0]) is not str:return [up(x) for x in v]
        op=v[0]
        if op==a:
            if len(v)!=2:raise ValueError('bad shared node')
            return shared(v[1])
        if op==b:
            cols=get(env['columns'],v[1])
            if len(cols)!=len(v)-2 or len(set(cols))!=len(cols):raise ValueError('bad row')
            return {k:up(x) for k,x in zip(cols,v[2:])}
        if op==c:
            return ''.join(x if type(x) is str else get(env['passages'],x) for x in v[1:])
        if op==d:
            arr=[]
            for p in v[1:]:
                if type(p) is list:arr.extend(up(x) for x in p)
                else:arr.extend(group(p))
            return arr
        if op==j:
            if len(v)!=3 or type(v[1]) is not int or not 0<=v[1]<len(STYLES):raise ValueError('bad textual JSON')
            return json_style(up(v[2]),v[1])
        return [up(x) for x in v]
    try:
        return up(env['record'])
    finally:
        shared.cache_clear()
        group.cache_clear()

LAYOUT_GUIDE = ("Read source_prefix first, then the complete expanded record, then source_suffix. "
    "source_syntax identifies the original JSON spelling (or verbatim_text for a single string). "
    "Prefix and suffix are original text. The remaining representation fields explain the notation only.")
PLAIN_GUIDE = ("The complete original JSON is under record. Its field and item order are unchanged. "
    "All source identifiers retain their native meanings. " + LAYOUT_GUIDE)


def _source_parts(source):
    """Find a literal prefix + one native JSON value + literal suffix, or use all text.

    Recognize *only* spellings we can reproduce exactly. Unrecognized JSON and
    duplicated keys stay as literal text; they are never normalized or dropped.
    Native role prompts and grading packets have JSON objects or arrays, optionally
    preceded by a brief prose instruction. Limit exploratory parse attempts.
    """
    def pairs(p):
        d = dict(p)
        if len(d) != len(p):
            raise ValueError("duplicate key")
        return d
    def invalid(_):
        raise ValueError("nonfinite number")
    decoder = json.JSONDecoder(object_pairs_hook=pairs, parse_constant=invalid)
    best = None
    for n, match in enumerate(re.finditer(r'[\[{]', source, 0)):
        i = match.start()
        if i > 65536 or n >= 16:
            break
        try:
            value, end = decoder.raw_decode(source, i)
        except (ValueError, RecursionError):
            continue
        size = end - i
        if best and size <= best[0]:
            continue
        # A brace pair within a line of ordinary prose is not useful structure.
        if (i or end < len(source)) and size < min(320, len(source) // 3):
            continue
        original = source[i:end]
        for j, label in enumerate(STYLES):
            if json_style(value, j) == original:
                best = (size, value, source[:i], source[end:], label)
                break
        if best and (end == len(source) or size * 2 > len(source)):
            break
    if best:
        _, value, prefix, suffix, syntax = best
        return value, prefix, suffix, syntax
    return source, '', '', 'verbatim_text'


def decode(wire, mode=None):
    """Restore the exact original string. Pass receipt mode for unambiguous native data."""
    if type(wire) is not str:
        raise TypeError("input must be a string")
    if mode == 'native':
        return wire
    if mode is None:
        # The serializer writes format first. Ordinary, unwrapped source is opaque.
        mode = next((m for m in (FORMAT, PLAIN)
                     if wire.startswith('{"format":' + dump(m) + ',')), 'native')
        if mode == 'native':
            return wire
    if mode not in (FORMAT, PLAIN):
        raise ValueError("unknown readable input mode")
    env = load(wire)
    if type(env) is not dict or env.get('format') != mode:
        raise ValueError("input format does not match receipt")
    if mode == PLAIN:
        if env.get('guide') != PLAIN_GUIDE:
            raise ValueError("unknown compact JSON representation")
        value = env['record']
    else:
        if env.get('source_layout') != LAYOUT_GUIDE:
            raise ValueError("unknown source layout")
        value = _expand_record(env)
    syntax = env['source_syntax']
    if syntax == 'verbatim_text':
        if type(value) is not str:
            raise ValueError("verbatim_text record must be a string")
        middle = value
    elif syntax in STYLES:
        middle = json_style(value, STYLES.index(syntax))
    else:
        raise ValueError("unknown source syntax")
    return env['source_prefix'] + middle + env['source_suffix']


def encode(source, limit=LIMIT):
    """Return (wire, metadata). Never trim history, change an instruction or invent facts."""
    if type(source) is not str:
        raise TypeError("input must be a string")
    if type(limit) is not int or not 0 < limit <= LIMIT:
        raise ValueError("invalid CLI input limit")
    before = metric(source)
    original_hash = digest(source)
    best = before

    def accept(wire, mode, **extra):
        nonlocal best
        after = before if mode == 'native' else metric(wire)
        if after['utf16_units'] < best['utf16_units']:
            best = after
        if after['utf16_units'] > limit:
            return None
        if mode != 'native' and decode(wire, mode) != source:
            raise ValueError("codec roundtrip did not match exact ordered source")
        return wire, dict(mode=mode, limit=limit, before=before, after=after,
            source_input_sha256=original_hash,
            wire_input_sha256=original_hash if mode == 'native' else digest(wire),
            ordered_roundtrip_verified=True, **extra)

    if before['utf16_units'] <= limit:
        return accept(source, 'native')
    value, prefix, suffix, syntax = _source_parts(source)
    layout = dict(source_syntax=syntax, source_prefix=prefix, source_suffix=suffix)
    if syntax != 'verbatim_text' and not syntax.startswith('compact_'):
        result = accept(dump(dict(format=PLAIN, guide=PLAIN_GUIDE, **layout, record=value)), PLAIN)
        if result:
            return result

    store = Store(value)
    try:
        for mask in (15, 7, 31, 3):
            base = store.pack(mask)
            for tight in (False, True):
                env = compact_book(base, store) if tight else base
                wire = dump(dict(format=FORMAT, source_layout=LAYOUT_GUIDE, **layout, **{
                    k: v for k, v in env.items() if k != 'format'}))
                result = accept(wire, FORMAT, compact_columns=tight)
                if result:
                    return result
    finally:
        # No cross-call source fragments in module-level token cache.
        _crc.cache_clear()
    raise SizeLimit(dict(limit=limit, before=before, shortest_encoded=best))
