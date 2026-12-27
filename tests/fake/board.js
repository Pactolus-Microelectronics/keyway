// The practice board behind the fake serial port: one line in, its answers out, then an empty line.
// Only the public card is loaded. The character 1 stands for a restart.
const fs = require('fs'), vm = require('vm'), site = __dirname + '/../../console/';
const box = { atob, Uint8Array, Uint16Array, String };
vm.createContext(box);
for (const f of ['core.js', 'cards.js']) vm.runInContext(fs.readFileSync(site + f, 'utf8'), box);
vm.runInContext(fs.readFileSync(site + 'sim.js', 'utf8') + ';this.Board = PracticeBoard', box);
let board = new box.Board(box.KW_CORE, box.KW_CARDS);
require('readline').createInterface({ input: process.stdin }).on('line', line => {
  if (line === '\x01') { board = new box.Board(box.KW_CORE, box.KW_CARDS); process.stdout.write('{"r":"boot"}\n\n'); }
  else process.stdout.write(board.exec(line).map(l => l + '\n').join('') + '\n');
});
