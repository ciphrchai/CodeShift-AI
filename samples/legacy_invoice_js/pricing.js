// pricing.js - invoice pricing rules (ES5 prototypes)
// MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

var money = require('./money');

var COUPONS = {
    'SAVE10': { type: 'pct', value: 10 },
    'FLAT5': { type: 'flat', value: 5 },
    'VIP': { type: 'pct', value: 15 }
};

function Invoice(order) {
    this.id = order.id;
    this.customer = order.customer || 'UNKNOWN';
    this.region = order.region || 'CA';
    this.lines = order.lines || [];
    this.coupons = order.coupons || [];
}

Invoice.prototype.subtotal = function () {
    var s = 0;
    for (var i = 0; i < this.lines.length; i++) {
        var l = this.lines[i];
        var q = money.parseQty(l.qty);
        if (q < 0) {
            continue;   // silently drop returns
        }
        s += q * l.price;
    }
    return s;
};

Invoice.prototype.discount = function (sub) {
    var remaining = sub;
    var total = 0;
    for (var i = 0; i < this.coupons.length; i++) {
        var c = COUPONS[this.coupons[i]];
        if (!c) {
            continue;
        }
        var d = c.type == 'pct' ? remaining * c.value / 100 : c.value;
        if (d > remaining) {
            d = remaining;
        }
        remaining -= d;
        total += d;
    }
    return total;
};

Invoice.prototype.itemCount = function () {
    var n = 0;
    for (var i = 0; i < this.lines.length; i++) {
        var q = money.parseQty(this.lines[i].qty);
        if (q > 0) n += q;
    }
    return n;
};

Invoice.prototype.compute = function () {
    var sub = this.subtotal();
    var disc = this.discount(sub);
    var taxable = sub - disc;
    var tax = money.round2(taxable * money.taxRateFor(this.region));
    return {
        invoice_id: this.id,
        customer: this.customer,
        region: this.region,
        items: this.itemCount(),
        subtotal: money.round2(sub),
        discount: money.round2(disc),
        tax: tax,
        total: money.round2(taxable + tax)
    };
};

module.exports = {
    Invoice: Invoice,
    COUPONS: COUPONS
};
