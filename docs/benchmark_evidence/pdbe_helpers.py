import json, os, sys, urllib.request, xml.etree.ElementTree as ET
def get(u):
    import time
    for i in range(5):
        try:
            with urllib.request.urlopen(u, timeout=90) as r: return r.read().decode()
        except Exception as e:
            err=e; time.sleep(2)
    # Name the URL. Without it a failure deep in a long build is a bare HTTPError with no way
    # to tell which of ~500 calls failed, and the only way to find out is to run it again.
    raise RuntimeError(f"{type(err).__name__} after 5 attempts for {u}: {err}") from err
def uni(acc):
    j=json.loads(get(f"https://rest.uniprot.org/uniprotkb/{acc}.json"))
    feats=[(f["type"],f.get("description"),f["location"]["start"]["value"],f["location"]["end"]["value"]) for f in j.get("features",[]) if f["type"] in("Domain","Region","Repeat","Zinc finger","Motif")]
    return dict(acc=acc,id=j["uniProtkbId"],name=j["proteinDescription"].get("recommendedName",{}).get("fullName",{}).get("value"),length=j["sequence"]["length"],feats=feats)
def mapping(pdb):
    return json.loads(get(f"https://www.ebi.ac.uk/pdbe/api/mappings/uniprot/{pdb}"))[pdb.lower()]["UniProt"]
# RETIRED PATH. The PISA XML service this reads
# (https://www.ebi.ac.uk/pdbe/pisa/cgi-bin/interfaces.pisa?<pdb>) now returns an Angular
# single-page application instead of XML, for every entry including the five already in the
# benchmark - so this function raises ParseError wherever it is called. It is kept because it
# is the provenance of the ground truth committed before 2026-12-25, and because the service
# may come back. The live path is graph_interface() below.
def interface(pdb,a,b):
    m=mapping(pdb)
    if a not in m or b not in m: return None
    chains={}
    for acc in (a,b):
        chains[acc]={}
        for x in m[acc]["mappings"]: chains[acc].setdefault(x["chain_id"],[]).append(x)
    root=ET.fromstring(get(f"https://www.ebi.ac.uk/pdbe/pisa/cgi-bin/interfaces.pisa?{pdb.lower()}"))
    best=None
    for itf in root.iter("interface"):
        mols=itf.findall("molecule")
        cid=[mm.find("chain_id").text for mm in mols]
        if len(cid)!=2: continue
        ca,cb=cid
        for x,y in ((ca,cb),(cb,ca)):
            if x in chains[a] and y in chains[b]:
                area=float(itf.find("int_area").text)
                if best is None or area>best[0]: best=(area,itf.find("id").text,x,y,mols,cid)
    return best,chains
T={"ALA":"A","ARG":"R","ASN":"N","ASP":"D","CYS":"C","GLN":"Q","GLU":"E","GLY":"G","HIS":"H","ILE":"I","LEU":"L","LYS":"K","MET":"M","PHE":"F","PRO":"P","SER":"S","THR":"T","TRP":"W","TYR":"Y","VAL":"V"}
SEQ={}
def useq(acc):
    if acc not in SEQ: SEQ[acc]="".join(get(f"https://rest.uniprot.org/uniprotkb/{acc}.fasta").splitlines()[1:])
    return SEQ[acc]
def unp(chains_acc,chain,seq):
    for mp in chains_acc[chain]:
        a=mp["start"]["author_residue_number"]; e=mp["end"]["author_residue_number"]
        if a is None:
            if e is None: raise ValueError("no author numbering")
            a=e-(mp["end"]["residue_number"]-mp["start"]["residue_number"])
        if e is None: e=a+(mp["end"]["residue_number"]-mp["start"]["residue_number"])
        if a<=seq<=e: return seq+mp["unp_start"]-a, True
    return seq, False

if __name__=="__main__":
    pdb,a,b=sys.argv[1:4]
    for acc in (a,b): print(json.dumps(uni(acc)))
    r=interface(pdb,a,b)
    if not r or not r[0]: print("no interface"); sys.exit()
    best,chains=r
    area,iid,ca,cb,mols,cid=best
    print("interface",iid,"area",area,"chains",ca,cb)
    for mm in mols:
        ch=mm.find("chain_id").text; acc=a if ch==ca else b
        res=[(int(rr.find("seq_num").text),rr.find("name").text,float(rr.find("bsa").text)) for rr in mm.iter("residue") if float(rr.find("bsa").text)>0]
        u=[]; bad=0
        for s,n,bsa in res:
            try: v,ok=unp(chains[acc],ch,s)
            except ValueError: v,ok=s,True
            if not ok: print("  unmapped",ch,s,n); continue
            if useq(acc)[v-1]!=T.get(n,"?"): bad+=1; print("  MISMATCH",ch,s,n,"->unp",v,useq(acc)[v-1])
            u.append(v)
        print("residue-name mismatches vs UniProt seq:",bad,"of",len(res))
        print(ch,acc,"n_bsa>0:",len(res),"unp range",min(u) if u else None,max(u) if u else None)
        print(sorted(u))


# --- live path: PDBe graph API ------------------------------------------------------------
# https://www.ebi.ac.uk/pdbe/graph-api/uniprot/interface_residues/<acc> returns, per partner,
# the residues of <acc> that form the interface with that partner, already in UniProt
# numbering - so no SIFTS conversion is needed and the whole class of author-numbering
# problems the PISA path had to handle does not arise. It does NOT report an interface area,
# so int_area and pisa_interface_id cannot be produced from it.
GRAPH = "https://www.ebi.ac.uk/pdbe/graph-api/uniprot/interface_residues"
_GRAPH_CACHE = {}


# These responses are large and slow (minutes each) and the whole build is ~500 calls, so a
# crash halfway used to mean refetching everything. Cached on disk, keyed by accession.
GRAPH_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".graph_cache")


def graph_rows(acc):
    if acc not in _GRAPH_CACHE:
        os.makedirs(GRAPH_CACHE_DIR, exist_ok=True)
        f = os.path.join(GRAPH_CACHE_DIR, f"{acc}.json")
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
        else:
            text = get(f"{GRAPH}/{acc}")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(text)
        d = json.loads(text)
        _GRAPH_CACHE[acc] = (d.get(acc) or {}).get("data") or []
    return _GRAPH_CACHE[acc]


def graph_interface(pdb, acc, partner):
    """Interface residues of `acc` against `partner`, as seen in entry `pdb`.

    Returns (kept, dropped, checked, chains). Each residue's three-letter code is checked
    against the UniProt sequence exactly as appendix A-4 does for the PISA path, so a residue
    the API places at a position that does not hold that amino acid is dropped and reported,
    never silently kept.
    """
    keep, drop, checked, chains = [], [], 0, set()
    seq = useq(acc)
    for row in graph_rows(acc):
        if row.get("accession") != partner:
            continue
        for res in row.get("residues") or []:
            hits = [e for e in (res.get("interactingPDBEntries") or [])
                    if str(e.get("pdbId", "")).lower() == pdb.lower()]
            if not hits:
                continue
            for e in hits:
                if e.get("chainIds"):
                    chains.add(str(e["chainIds"]))
            lo, hi = int(res["startIndex"]), int(res["endIndex"])
            # Codes are given for the two ends of a range only; interior positions carry none.
            codes = {lo: res.get("startCode"), hi: res.get("endCode")}
            for v in range(lo, hi + 1):
                checked += 1
                code = codes.get(v)
                if not (0 < v <= len(seq)):
                    drop.append({"unp_pos": v, "pdb_residue": code, "unp_residue": None,
                                 "why": "position outside the UniProt sequence"})
                    continue
                if code and seq[v - 1] != T.get(code, "?"):
                    drop.append({"unp_pos": v, "pdb_residue": code, "unp_residue": seq[v - 1],
                                 "why": "residue name does not match the UniProt sequence"})
                    continue
                keep.append(v)
    return sorted(set(keep)), drop, checked, sorted(chains)
