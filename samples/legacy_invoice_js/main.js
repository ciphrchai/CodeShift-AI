// main.js - INVSYS batch invoice generator (entrypoint)
// usage: node main.js <orders.json>
// MIT License - CodeShift AI demo sample (synthetic legacy code, intentionally outdated)

var fs = require('fs');
var pricing = require('./pricing');
var money = require('./money');

function main(argv) {
    var path = argv[2];
    if (!path) {
        console.log(JSON.stringify({ error: 'USAGE', message: 'node main.js <orders.json>' }));
        return 1;
    }
    var raw;
    try {
        raw = fs.readFileSync(path, 'utf8');
    } catch (e) {
        console.log(JSON.stringify({ error: 'CANNOT_READ', file: path }));
        return 2;
    }
    var data = JSON.parse(raw);
    var out = [];
    var grand = 0;
    var orders = data.orders || [];
    for (var i = 0; i < orders.length; i++) {
        if (!orders[i].region) {
            orders[i].region = data.default_region;
        }
        var inv = new pricing.Invoice(orders[i]);
        var r = inv.compute();
        if (r.items == 0) {
            continue;   // skip empty invoices
        }
        grand += r.total;
        out.push(r);
    }
    console.log(JSON.stringify({
        generated_by: 'INVSYS 1.4',
        invoices: out,
        count: out.length,
        grand_total: money.round2(grand)
    }, null, 2));
    return 0;
}

process.exitCode = main(process.argv);
