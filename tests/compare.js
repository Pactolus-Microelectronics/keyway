const fs=require('fs'),vm=require('vm'),[,,site,tmp]=process.argv;const c={atob,Uint8Array,Uint16Array,String,module:undefined,console};vm.createContext(c);
for(const f of['core.js','cards.js',...(fs.existsSync(site+'/cards-private.js')?['cards-private.js']:[]),'sim.js'])vm.runInContext(fs.readFileSync(site+'/'+f,'utf8')+(f=='sim.js'?';this.P=PracticeBoard':''),c);
const b=new c.P(c.KW_CORE,c.KW_CARDS);const out=JSON.parse(fs.readFileSync(tmp+'/cmds.json')).flatMap(l=>b.exec(l));
const arm=fs.readFileSync(tmp+'/arm.txt','utf8').split('\n');let bad=0;arm.forEach((l,i)=>{if(l!==out[i]&&bad++<6)console.log(i,'\n ARM ',l.slice(0,200),'\n PAGE',(out[i]||'').slice(0,200))});console.log('lines',arm.length,out.length,'different',bad);
// Only the first answer may differ: it holds the processor's own ID.
process.exit(bad>1||arm.length!==out.length?1:0);
