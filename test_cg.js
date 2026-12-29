const assert=require('node:assert/strict')
const html=require('node:fs').readFileSync('dashboard.html','utf8')
const {gravityEstimate,gravityLap}=new Function(html.slice(html.indexOf('function gravityEstimate'),html.indexOf('const gravityUI'))+';return {gravityEstimate,gravityLap}')()
const p={mass:1000,front:450,base:2600,known:420,frontRef:45,rearRef:60}
const g=gravityEstimate(p)
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-8,[a,b].join(' vs '))
near(g.x,1430)
near(g.height,420)
const lift=260,raised=450+1000*(420-310)/2600*lift/Math.sqrt(2600**2-lift**2)
const tilted={...p,known:undefined,tilt:1,radius:310,lift,raised}
near(gravityEstimate(tilted).height,420)
for(const invalid of [{mass:450},{front:0},{raised:450},{lift:2600},{radius:undefined}])assert.equal(gravityEstimate({...tilted,...invalid}),null)
const lap={extra:{front_ride_height_m:{avg:43},rear_ride_height_m:{avg:61}}}
near(gravityLap(p,g,lap),419.65)
assert.equal(gravityLap(p,g,{}),null)
assert.equal(gravityLap({...p,rearRef:undefined},g,lap),null)
console.log('CG OK')
assert.equal(gravityLap(p,gravityEstimate({...p,known:undefined}),lap),null)
