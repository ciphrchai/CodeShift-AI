// money.js - currency helpers for INVSYS (circa 2011, ES5)
// MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

var TAX_TABLE = {
    'CA': 0.0725,
    'NY': 0.08875,
    'TX': 0.0625,
    'OR': 0
};

var DEFAULT_TAX = 0.05;

function round2(n) {
    // classic JS rounding: half-up on the binary float, NOT banker's rounding
    return Math.round(n * 100) / 100;
}

function formatMoney(n) {
    return '$' + n.toFixed(2);
}

function taxRateFor(region) {
    if (TAX_TABLE.hasOwnProperty(region)) {
        return TAX_TABLE[region];
    }
    return DEFAULT_TAX;
}

function parseQty(q) {
    var n = parseInt(q);   // no radix, accepts "3 boxes" -> 3
    if (isNaN(n)) {
        n = 0;
    }
    return n;
}

module.exports = {
    round2: round2,
    formatMoney: formatMoney,
    taxRateFor: taxRateFor,
    parseQty: parseQty,
    TAX_TABLE: TAX_TABLE
};
