"""对账面相位及倾斜矢高，记录尚待实现行的真实返回值。"""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

from case_variants import CASES
from record_operand_truth import DEST, capture_operand
from record_rays import _save
from rtc.zmx import decode_zmx_bytes


def record(zos):
    folder = DEST / "modes"
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        for case in ("sequential","iris"):
            text = decode_zmx_bytes((CASES / f"{case}.zmx").read_bytes()).replace("\r\n","\n")
            for kind in ("base","phase"):
                path = CASES / f"{case}.zmx"
                if kind == "phase":
                    start, stop = text.index("SURF 1\n"), text.index("SURF 2\n")
                    block = re.sub(r"TYPE \w+", "TYPE BINARY_2", text[start:stop])
                    block += '  PARM 0 1\n  XDAT 1 2\n  XDAT 2 5\n  XDAT 3 0.8\n  XDAT 4 -0.13\n'
                    path = Path(tmp) / f"{case}-phase.zmx"
                    path.write_text(text[:start]+block+text[stop:],encoding="utf-16")
                zos.load(path)
                rows = []
                for s in (1,2):
                    for x,y in ((.3,-.4),(-.7,.2)):
                        if kind == "phase" and s == 1:
                            for mode, rem in ((1,0),(2,0)):
                                for ori in range(4):
                                    capture_operand(zos, rows, "PSLP",s,mode,[x,y,rem,ori])
                                for sel in (0,):
                                    capture_operand(zos, rows, "SPHS",s,mode,[x,y,sel,rem])
                        else:
                            capture_operand(zos, rows, "SPHS",s,1,[x,y,0,0])
                            capture_operand(zos, rows, "PSLP",s,1,[x,y,0,2])
                        for sel in range(5):
                            capture_operand(zos, rows, "SPHD",s,0,[x,y,sel])
                        for tilt in ((.13,0.,0.,0.),(0.,12.,0.,0.),(.1,-7.,3.,11.)):
                            capture_operand(zos, rows, "TSAG",s,1,[x,y,*tilt])
                        for k in (0,1,2,6):
                            capture_operand(zos, rows, "BFSD",s,k,[0.,.8])
                if kind=="base":
                    for w,f,fx in ((1,1,10.),(2,2,25.)):
                        for n in ("MECA","MECS","MECT"):
                            capture_operand(zos, rows, n,0,w,[f,fx,.1,-.3])
                        for code in range(4):
                            capture_operand(zos, rows, "ERFP",1,w,[f,code,.4,0.])
                _save(folder / (path.stem+".json"), {"case":case,"rows":rows,
                      **({"zmx":decode_zmx_bytes(path.read_bytes())} if kind=="phase" else {})})
