import sys,struct,collections;sys.path.insert(0,'.')
from cratedeck.pdb import *
from cratedeck.pdb_write import *
P=sys.argv[1] if len(sys.argv)>1 else "/Volumes/USB/PIONEER/rekordbox/export.pdb"
p=Pdb(P)
kinds={T_TRACKS:("track",parse_track),T_GENRES:("genre",lambda r,o:parse_named(r,o,"genre")),T_ARTISTS:("artist",lambda r,o:parse_named(r,o,"artist")),
 T_ALBUMS:("album",lambda r,o:parse_named(r,o,"album")),T_LABELS:("label",lambda r,o:parse_named(r,o,"genre")),T_KEYS:("key",lambda r,o:parse_named(r,o,"key")),
 T_COLORS:("color",lambda r,o:parse_named(r,o,"color")),T_PLTREE:("pltree",parse_playlist_node),T_PLENT:("plent",parse_playlist_entry)}
res=collections.Counter(); bad={}
for i,pg in p.pages.items():
    if pg.flags&0x40 or i==0 or pg.type not in kinds: continue
    name,fn=kinds[pg.type]
    live=[(idx,o) for idx,(o,pr) in enumerate(pg.rows) if pr]
    for idx,o in live:
        d=fn(pg.raw,HEAP+o)
        e=ENC[pg.type](d,idx)
        nxt=[oo for oo,_ in pg.rows if oo>o]
        end=(min(nxt) if nxt else None)
        real=pg.raw[HEAP+o:HEAP+o+len(e)]
        cmp_len=len(e.rstrip(b'\x00')) if pg.type!=T_PLENT else len(e)
        okb = real[:cmp_len]==e[:cmp_len]
        oklen = True
        res[(name,okb,oklen)]+=1
        if not okb and name not in bad: bad[name]=(d,real.hex(),e.hex())
for k,v in sorted(res.items()): print(k,v)
for k,(d,r,e) in bad.items():
    print("BAD",k,d);print(" real",r[:200]);print(" mine",e[:200])
