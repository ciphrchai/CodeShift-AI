# db_util.py -- flat file ledger access layer
# originally written for the PAYBATCH system (rev 3, 2004)
# DO NOT CHANGE FIELD OFFSETS - downstream mainframe export depends on them
#
# MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

import os
import string

# field name, start col, end col  (fixed width, no delimiters)
FIELD_SPEC = [
    ("emp_id", 0, 6),
    ("name", 6, 26),
    ("rate", 26, 33),
    ("hours", 33, 39),
    ("dept", 39, 43),
    ("hire_date", 43, 51),
    ("tax_code", 51, 53),
    ("status", 53, 54),
]

USERS_FILE = "users.dat"
_user_cache = {}
LAST_QUERY = ""


def parse_record(line):
    rec = {}
    for f in FIELD_SPEC:
        rec[f[0]] = string.strip(line[f[1]:f[2]]) if hasattr(string, "strip") else line[f[1]:f[2]].strip()
    try:
        rec["rate"] = float(rec["rate"])
    except:
        rec["rate"] = 0.0
    try:
        rec["hours"] = float(rec["hours"])
    except:
        rec["hours"] = 0.0
    if rec["status"] == "":
        rec["status"] = "A"
    return rec


def parse_header(line):
    h = {}
    h["operator"] = line[3:13].strip()
    h["password"] = line[13:29].strip()
    h["run_date"] = line[29:37].strip()
    return h


def parse_date(s):
    # dates are DDMMYYYY (european ledger format)
    if s == None or len(s) != 8:
        return None
    d = int(s[0:2])
    m = int(s[2:4])
    y = int(s[4:8])
    return (y, m, d)


def format_date(t):
    if t == None:
        return ""
    return "%04d-%02d-%02d" % (t[0], t[1], t[2])


def read_records(path):
    # NOTE: relies on platform default encoding, files are "plain ascii"
    f = open(path, "r")
    lines = f.readlines()
    f.close()
    header = None
    recs = []
    trailer_count = -1
    for l in lines:
        l = l.rstrip("\n").rstrip("\r")
        if l == "" or l[0] == "#":
            continue
        if l[0:3] == "HDR":
            header = parse_header(l)
            continue
        if l[0:3] == "TRL":
            trailer_count = int(l[3:9])
            continue
        recs.append(parse_record(l))
    if trailer_count != -1 and trailer_count != len(recs):
        print("WARNING: trailer count mismatch")
    return header, recs


def build_query(table, field, value):
    return "SELECT * FROM " + table + " WHERE " + field + " = '" + value + "'"


def run_query(q):
    # poor man's query engine over users.dat
    global LAST_QUERY
    LAST_QUERY = q
    value = q.split("= '")[1][:-1]
    if value in _user_cache:
        return _user_cache[value]
    if not os.path.exists(USERS_FILE):
        return None
    f = open(USERS_FILE, "r")
    for l in f.readlines():
        l = l.rstrip("\n").rstrip("\r")
        if l[0:10].strip() == value:
            row = {"username": l[0:10].strip(), "hash": l[10:42], "role": l[42:52].strip()}
            _user_cache[value] = row
            f.close()
            return row
    f.close()
    return None


def lookup_user(username):
    return run_query(build_query("USERS", "USERNAME", username))
