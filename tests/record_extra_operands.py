"""在两个标准案例及其非球面变体上记录扩展参数、材料和成像指标。"""

import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from case_variants import CASES
from record_operand_truth import DEST
from record_rays import _save
from rtc.zmx import decode_zmx_bytes


def parameter_lens(case):
    text = decode_zmx_bytes((CASES / f"{case}.zmx").read_bytes())
    start = re.search(r"(?m)^SURF 1\s*$", text).end()
    stop = re.search(r"(?m)^SURF 2\s*$", text).start()
    section = re.sub(r"(?m)^\s*TYPE\s+\S+[^\n]*", "\n  TYPE EVENASPH", text[start:stop])
    section = re.sub(r"(?m)^\s*(?:PARM|TCED)\s+[^\n]*", "", section)
    params = "".join(f"  PARM {i} {(-0.12)**i * 1e-8:.17g}\n" for i in range(1, 9))
    return text[:start] + section.rstrip() + "\n  TCED 13.25\n" + params + text[stop:]


def samples(variant):
    for s in (1, 2, 3):
        for i in range(1, 9):
            for op in ("GT", "LT", "VA"):
                yield f"P{i}{op}", s, 0, []
        for op in ("GT", "LT", "VA"):
            yield "TC"+op, s, 0, []
            for col in (1, 3, 9):
                yield "XD"+op, s, col, []
    if variant:
        return
    for s, w in ((1, 1), (2, 2), (3, 0)):
        for op in ("DLTN","GRMN","GRMX","LPTD","TRAN","BIPF",*(f"I{i}{suffix}" for i in range(1,7)
                                                            for suffix in ("GT","LT","VA"))):
            yield op, s, w, [.2,-.4,.3,-.25] if op in ("BIPF","TRAN") else []
    for samp,w,field,freq in ((1,1,1,0.),(1,1,1,10.),(1,2,2,15.),(2,2,2,25.)):
        for name in ("MTH","MSW"):
            for axis in "NSTXA":
                yield name+axis,samp,w,[field,freq]
        for op in ("GMTN","GMTX"):
            yield op,samp,w,[field,freq,0.,1.]
        yield "MECA",w,field,[freq,.1,-.3]


def record(zos):
    folder = DEST / "extra"
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        for case in ("sequential", "iris"):
            for variant in (False, True):
                path = CASES / f"{case}.zmx"
                if variant:
                    path = Path(tmp) / f"{case}-parameters.zmx"
                    path.write_text(parameter_lens(case), encoding="utf-16")
                zos.load(path)
                rows = []
                for name, i, j, data in samples(variant):
                    val = zos.operand(name,i,j,data)
                    rows.append([name,i,j,data,val if math.isfinite(val) else None])
                _save(folder / (path.stem + ".json"), {"case":case,"variant":variant,"rows":rows})
                print(f"[extra operands {path.stem}] {len(rows)} measurements", flush=True)


    record_surfaces(zos)
    record_frequency_and_gradient(zos)

def record_surfaces(zos):
    import json

    folder = DEST / "shape"
    folder.mkdir(parents=True, exist_ok=True)
    template = json.loads((DEST.parent / "surfaces/XPOLYNOM.json").read_bytes())["zmx"]
    first_surface = template[template.index("SURF 1\r\n"):template.index("SURF 2\r\n")]
    with TemporaryDirectory() as tmp:
        for case in ("sequential", "iris"):
            base = decode_zmx_bytes((CASES / f"{case}.zmx").read_bytes()).replace("\r\n", "\n")
            for kind in ("base", "extended"):
                if kind == "base":
                    path = CASES / f"{case}.zmx"
                else:
                    start = base.index("SURF 1\n")
                    stop = base.index("SURF 2\n")
                    path = Path(tmp) / f"{case}-extended.zmx"
                    path.write_text(base[:start] + first_surface + base[stop:], encoding="utf-16")
                zos.load(path)
                rows = []
                def capture(name, s, j, d):
                    val = zos.operand(name, s, j, d)
                    rows.append([name,s,j,d,val if math.isfinite(val) else None])
                for s in (1,2):
                    for col in (1,2,5,6,14,232):
                        for n in ("XDVA","XDGT","XDLT"):
                            capture(n,s,col,[])
                    if kind == "extended":
                        continue
                    for x,y in ((0.,0.), (.35,-.5),(-.7,.9)):
                        for n in ("SDRV","SCUR","OGSS","SPHD"):
                            for k in range(5):
                                capture(n,s,0,[x,y,k])
                        for ori in range(4):
                            for n in ("SSLP","SCRV"):
                                capture(n,s,0,[x,y,0,0,0,ori])
                        for n in ("SAGX","SAGY","HACG","FOUC","QOAC","HYLD","BIPF","TRAN"):
                            capture(n,s,1,[x,y,.1,.2])
                        capture("TSAG",s,0,[x,y,0.,0.,0.,0.])
                        for mode in (1,2):
                            for n in ("TSAG","SSLP","SCRV"):
                                capture(n,s,mode,[x,y,0,0,0,0])
                _save(folder / (path.stem + ".json"), {"case":case,"variant":kind,"rows":rows,
                      **({"zmx":decode_zmx_bytes(path.read_bytes())} if kind == "extended" else {})})


def record_frequency_and_gradient(zos):
    folder = DEST / "diagnostics"
    folder.mkdir(parents=True, exist_ok=True)
    for case in ("sequential", "iris"):
        path = CASES / f"{case}.zmx"
        zos.load(path)
        rows = []
        def capture(n, i, j, d):
            v = zos.operand(n, i, j, d)
            rows.append([n,i,j,d,v if math.isfinite(v) else None])
        for w,f in ((1,1), (2,2)):
            for pitch in (0., 1., 2.):
                for freq in (1., 5., 10., 15.625, 31.25, 62.5, 125., 250.):
                    for n in ("MTHS","MTHT"):
                        capture(n,1,w,[f,freq,0,0,pitch])
            for freq in range(5,306,10):
                for n in ("MTFS","MTFT"):
                    for grid in (0,1):
                        capture(n,1,w,[f,freq,grid,0])
                for n in ("MSWS","MSWT"):
                    capture(n,1,w,[f,freq])
        _save(folder / (case+".json"), {"case":case,"rows":rows})
        row = zos.system.LDE.GetSurfaceAt(1)
        row.ChangeType(row.GetSurfaceTypeSettings(zos.zosapi().Editors.LDE.SurfaceType.Gradient1))
        for param,val in (("par2",1.62),("par3",-.003)):
            zos.set_param("1."+param,val)
        rows = []
        for w in (0,1,2):
            for n in ("DLTN","GRMN","GRMX","LPTD",*(f"I{i}{suffix}" for i in range(1,7)
                                                        for suffix in ("GT","LT","VA"))):
                capture(n,1,w,[])
        _save(folder / (case+"-gradient.json"), {"case":case,"surface":1,"par2":1.62,"par3":-.003,"rows":rows})
