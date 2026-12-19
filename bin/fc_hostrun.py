"""`compose hostrun`: what a verify host runs for the working Mac (fc_vhost). Today one thing, the e2e stage of the files it was sent. Run from
the copy's folder, it reads the request the working Mac wrote there, runs fc_e2e's stage here (this machine is the one the stage runs on, whatever
its own config says), prints what the stage prints, and writes the records to a result file the working Mac reads back. Imports only lower modules."""
import json, sys
from pathlib import Path
import fc_config, fc_e2e

HERE = Path(".compose-host")  # in the copy: the request, the result, and the cases' screenshots


def cmd_hostrun(argv):
    """`compose hostrun e2e <request.json>`; exits 0 when the stage ran to its end, whether or not its cases passed (the records say), 1 when it could not run."""
    if len(argv) != 2 or argv[0] != "e2e":
        sys.exit("usage: compose hostrun e2e <request.json>: run by compose on a verify host, never by hand")
    fc_config.apply_config(move=False)  # this machine's own keys and settings: the stage's models and jev run on them
    req = json.loads(Path(argv[1]).read_text())
    known = req["known"]
    known["marks"] = {int(k): v for k, v in known["marks"].items()}  # JSON keys are strings
    report, findings = {"e2e": []}, []
    fc_e2e.e2e_stage(Path.cwd(), req["cfg"], {}, report, findings, HERE.resolve(), retry=req["retry"], keep=req["keep"],
                     placed={"browser": req["browser"], "known": known})
    (HERE / "e2e-result.json").write_text(json.dumps({"records": report["e2e"]}))
