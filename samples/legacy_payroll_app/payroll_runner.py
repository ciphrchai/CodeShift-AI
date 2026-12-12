# payroll_runner.py -- nightly batch payroll (PAYBATCH entrypoint)
# usage: python payroll_runner.py <input_file> [--csv] [--mask]
# exit codes: 0 ok, 2 usage, 3 auth failed, 4 not authorised, 5 bad file
#
# MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

import sys
import json
import db_util
import tax_calc
import auth_mod

VERSION = "3.2.1"


def process(recs, run_date, mask):
    results = []
    rejected = []
    totals = {"gross": 0.0, "tax": 0.0, "net": 0.0, "overtime": 0.0}
    for r in recs:
        if r["status"] == "T":
            rejected.append({"emp_id": r["emp_id"], "reason": "TERMINATED"})
            continue
        if r["rate"] <= 0:
            rejected.append({"emp_id": r["emp_id"], "reason": "BAD_RATE"})
            continue
        if r["hours"] > 80:
            rejected.append({"emp_id": r["emp_id"], "reason": "HOURS_LIMIT"})
            continue
        pay = tax_calc.calc_pay(r, run_date)
        name = r["name"]
        if mask:
            name = auth_mod.mask_name(name)
        row = {
            "emp_id": r["emp_id"],
            "name": name,
            "dept": r["dept"],
            "hours": r["hours"],
            "gross": pay["gross"],
            "overtime": pay["overtime"],
            "bonus": pay["bonus"],
            "tax": pay["tax"],
            "net": pay["net"],
        }
        results.append(row)
        totals["gross"] = totals["gross"] + pay["gross"]
        totals["tax"] = totals["tax"] + pay["tax"]
        totals["net"] = totals["net"] + pay["net"]
        totals["overtime"] = totals["overtime"] + pay["overtime"]
    for k in totals.keys():
        totals[k] = round(totals[k], 2)
    return results, rejected, totals


def main(argv):
    if len(argv) < 2:
        print("usage: payroll_runner.py <input_file> [--csv] [--mask]")
        return 2
    path = argv[1]
    mask = "--mask" in argv
    try:
        header, recs = db_util.read_records(path)
    except:
        print(json.dumps({"error": "CANNOT_READ_INPUT"}))
        return 5
    if header == None:
        print(json.dumps({"error": "NO_HEADER"}))
        return 5
    if not auth_mod.authenticate(header["operator"], header["password"]):
        print(json.dumps({"error": "AUTH_FAILED", "operator": header["operator"]}))
        return 3
    if not auth_mod.has_role(header["operator"], "PAYROLL"):
        print(json.dumps({"error": "NOT_AUTHORISED", "operator": header["operator"]}))
        return 4
    results, rejected, totals = process(recs, header["run_date"], mask)
    out = {
        "version": VERSION,
        "run_date": db_util.format_date(db_util.parse_date(header["run_date"])),
        "operator": header["operator"],
        "records": results,
        "rejected": rejected,
        "totals": totals,
        "count": len(results),
    }
    if "--csv" in argv:
        print("emp_id,name,dept,hours,gross,overtime,bonus,tax,net")
        for r in results:
            print("%s,%s,%s,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f" % (r["emp_id"], r["name"], r["dept"], r["hours"],
                  r["gross"], r["overtime"], r["bonus"], r["tax"], r["net"]))
    else:
        print(json.dumps(out, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
