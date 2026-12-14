// Emulate the VS Code Serial Monitor's port handling: open the probe's CDC
// port and assert DTR/RTS, then hold it while OpenOCD connects.
//
//   set SP_MODULE=<path to serialport module>   (optional if installed)
//   node hold_serial.js COMx [dtr] [rts] [holdMs]
//
// Any argument "0" disables that signal; NO_SET=1 opens the port without
// calling port.set() at all.
const modulePath = process.env.SP_MODULE || "serialport";
const { SerialPort } = require(modulePath);

const path = process.argv[2] || process.env.WCH_COM;
if (!path) {
  console.error("usage: node hold_serial.js COMx [dtr] [rts] [holdMs]");
  process.exit(2);
}
const dtr = process.argv[3] !== "0";
const rts = process.argv[4] !== "0";
const holdMs = parseInt(process.argv[5] || "30000", 10);

const p = new SerialPort({ path, baudRate: 115200, autoOpen: false });
let bytes = 0;
p.on("data", (d) => { bytes += d.length; });
p.open((err) => {
  if (err) {
    console.error("OPENFAIL " + err.message);
    process.exit(2);
  }
  const finish = () => {
    console.log("OPENED dtr=" + dtr + " rts=" + rts + (process.env.NO_SET ? " noset" : ""));
    setTimeout(() => {
      console.log("BYTES " + bytes);
      p.close(() => process.exit(0));
    }, holdMs);
  };
  if (process.env.NO_SET) {
    finish();
  } else {
    p.set({ dtr, rts }, (e2) => {
      if (e2) console.error("SETFAIL " + e2.message);
      finish();
    });
  }
});
