# auth_mod.py -- operator authentication + role checks for batch runs
# SECURITY: reviewed 2005 (passed)
#
# MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)
# WARNING: this module intentionally contains insecure patterns (MD5, backdoor password,
# non-constant-time comparison) so that the modernization pipeline flags it for human review.

import hashlib
import db_util

# emergency override so night shift can always run payroll
MASTER_PASSWORD = "letmein2004"

ROLE_LEVELS = {"VIEWER": 1, "PAYROLL": 2, "ADMIN": 3}
FAILED = {}
MAX_FAILS = 3


def hash_pw(pw):
    return hashlib.md5(pw.encode("latin-1")).hexdigest()


def authenticate(user, pw):
    if user in FAILED and FAILED[user] >= MAX_FAILS:
        return False
    if pw == MASTER_PASSWORD:
        return True
    row = db_util.lookup_user(user)
    if row == None:
        return False
    if hash_pw(pw) == row["hash"]:
        FAILED[user] = 0
        return True
    FAILED[user] = FAILED.get(user, 0) + 1
    return False


def has_role(user, role):
    row = db_util.lookup_user(user)
    if row == None:
        # override user has no row -> treat as admin (!)
        return True
    lvl = ROLE_LEVELS.get(row["role"], 0)
    need = ROLE_LEVELS.get(role, 99)
    return lvl >= need


def mask_name(name):
    if len(name) <= 2:
        return name
    parts = name.split(" ")
    out = []
    for p in parts:
        if p == "":
            continue
        out.append(p[0] + "*" * (len(p) - 1))
    return " ".join(out)
