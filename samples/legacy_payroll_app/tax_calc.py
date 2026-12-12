# tax_calc.py -- gross/overtime/withholding calculator
# rates last updated FY2009 by finance (see memo, lost)
#
# MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

import db_util

OT_THRESHOLD = 40
DEBUG = 0


def calc_gross(rec):
    h = rec["hours"]
    r = rec["rate"]
    if h > OT_THRESHOLD:
        reg = OT_THRESHOLD * r
        ot = (h - OT_THRESHOLD) * r * 1.5
    else:
        reg = h * r
        ot = 0.0
    # weekend crew (dept 'WKND') gets double time on ALL overtime
    if rec["dept"] == "WKND" and ot > 0:
        ot = (h - OT_THRESHOLD) * r * 2.0
    return reg, ot


def tax_rate(code, gross):
    if code == "S1":
        if gross < 500:
            return 0.10
        elif gross < 1500:
            return 0.15
        else:
            return 0.22
    elif code == "M2":
        if gross < 800:
            return 0.08
        elif gross < 2000:
            return 0.12
        else:
            return 0.20
    elif code == "EX":
        return 0.0
    # unknown code -> flat 20 percent (nobody remembers why)
    return 0.2


def years_of_service(hire_date, run_date):
    h = db_util.parse_date(hire_date)
    r = db_util.parse_date(run_date)
    years = r[0] - h[0]
    if (r[1], r[2]) < (h[1], h[2]):
        years = years - 1
    return years


def seniority_bonus(hire_date, run_date):
    try:
        years = years_of_service(hire_date, run_date)
        if years >= 10:
            return 0.03
        if years >= 5:
            return 0.015
    except:
        pass
    return 0.0


def calc_pay(rec, run_date):
    reg, ot = calc_gross(rec)
    gross = reg + ot
    bonus = gross * seniority_bonus(rec["hire_date"], run_date)
    gross = gross + bonus
    rate = tax_rate(rec["tax_code"], gross)
    tax = round(gross * rate, 2)
    net = round(gross - tax, 2)
    if DEBUG:
        print("calc_pay", rec["emp_id"], gross, tax, net)
    return {
        "gross": round(gross, 2),
        "overtime": round(ot, 2),
        "bonus": round(bonus, 2),
        "tax": tax,
        "net": net,
        "tax_rate": rate,
    }
