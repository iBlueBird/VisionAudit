import test from "node:test";
import assert from "node:assert/strict";
import { buildAudit, defaults } from "../lib/config.ts";
import { backendConfig, localRequest, limitedBody, proxy, proxyTarget } from "../lib/proxy.ts";
const token = "test-only-private-token-0123456789";
const env = {VISIONAUDIT_TOKEN: token,VISIONAUDIT_BACKEND_URL:"http://127.0.0.1:8000",VISIONAUDIT_DASHBOARD_PORT:"3000"};
test("validated request uses actual backend fields and defaults", ()=>{
  const r=buildAudit({...defaults,annotations:"yolo",classFile:"classes.txt",train:"images/train",test:"images/test"});
  assert.equal(r.config.annotations?.format,"yolo");
  assert.equal(r.config.duplicates?.leakage,true);
  assert.deepEqual(r.config.statistics?.splits.train,["images/train"]);
  assert.equal(r.config.max_pixels,25000000);
});
test("disabled modules are omitted; COCO uses distinct fields",()=>{
  const r=buildAudit({...defaults,quality:false,duplicates:false,statistics:false,annotations:"coco"});
  assert.equal(r.config.quality,undefined);assert.equal(r.config.duplicates,undefined);
  assert.equal(r.config.statistics,undefined);assert.equal(r.config.annotations?.annotation_file,"annotations.json");
  assert.equal(r.config.annotations?.class_file,undefined);
});
test("configuration rejects traversal, overlapping splits, NaN, invalid bounds and limits",()=>{
  for (const patch of [{dataset:"../x"},{dataset:"/tmp"},{maxPixels:"25000001"},{blur:"NaN"},
    {dark:"255",bright:"50"},{hamming:"64"},{minAspect:"2",maxAspect:"1"},{train:"a",test:"a/b"},
    {maxComparisons:"2000001"},{minProportion:"1.1"}]) assert.throws(()=>buildAudit({...defaults,...patch}));
});
test("fixed loopback backend with private token only",()=>{
  assert.equal(backendConfig(env).backend,"http://127.0.0.1:8000");
  for(const url of ["http://evil.invalid:8000","http://127.0.0.1:8000/redirect","https://127.0.0.1:8000","http://user@127.0.0.1:8000","http://127.0.0.1:8000/?target=x"]) assert.throws(()=>backendConfig({...env,VISIONAUDIT_BACKEND_URL:url}));
  assert.throws(()=>backendConfig({...env,VISIONAUDIT_TOKEN:""}));
});
test("route and query allowlist",()=>{
  const id="a".repeat(32);
  assert.equal(proxyTarget(["audits",id,"findings"],"GET",new URLSearchParams("table=images&limit=25")),"/api/v1/audits/"+id+"/findings?table=images&limit=25");
  assert.equal(proxyTarget(["audits","../etc"],"GET",new URLSearchParams()),null);
  assert.equal(proxyTarget(["audits",id,"findings"],"GET",new URLSearchParams("url=http://evil.invalid")),null);
  assert.equal(proxyTarget(["audits",id,"findings"],"GET",new URLSearchParams("limit=1&limit=2")),null);
  assert.equal(proxyTarget(["capabilities"],"POST",new URLSearchParams()),null);
});
test("Host and Origin checks on state-changing requests",()=>{
  const req=(host:string,origin?:string)=>new Request("http://localhost:3000/api/visionaudit/audits",{method:"POST",headers:{host,...(origin?{origin}:{})}});
  assert.equal(localRequest(req("localhost:3000","http://localhost:3000"),3000),true);
  assert.equal(localRequest(req("localhost:3000"),3000),false);
  assert.equal(localRequest(req("localhost:3000","https://evil.invalid"),3000),false);
  assert.equal(localRequest(req("evil.invalid","http://localhost:3000"),3000),false);
  assert.equal(localRequest(req("localhost:3000","http://127.0.0.1:3000"),3000),false);
});
test("bounded body and exact server-side credentials; no browser-provided secret forwarded",async()=>{
  await assert.rejects(limitedBody(new Response("abcdef").body,5),RangeError);
  const req=new Request("http://localhost:3000/api/visionaudit/audits",{method:"POST",headers:{host:"localhost:3000",origin:"http://localhost:3000","content-type":"application/json",authorization:"browser-secret"},body:'{"dataset_path":"."}'});
  const mock: typeof fetch=async (url,opts)=>{
    assert.equal(url,"http://127.0.0.1:8000/api/v1/audits");
    assert.equal(new Headers(opts?.headers).get("authorization"),"Bearer "+token);
    assert.equal(new Headers(opts?.headers).has("origin"),false);
    assert.equal(opts?.redirect,"error");
    return Response.json({audit_id:"a".repeat(32),state:"queued"},{status:202});
  };
  const r=await proxy(req,["audits"],env,mock);
  assert.equal(r.status,202);assert.equal(r.headers.get("Cache-Control"),"no-store");
  assert.equal((await r.text()).includes(token),false);
});
test("proxy does not call backend for invalid route or origin; sanitizes failure",async()=>{
  const req=new Request("http://localhost:3000/api/visionaudit/capabilities",{headers:{host:"localhost:3000"}});
  const mock:typeof fetch=async()=>{throw new Error("secret "+token)};
  assert.equal((await proxy(req,["not-allowed"],env,mock)).status,404);
  const r=await proxy(req,["capabilities"],env,mock);
  assert.equal(r.status,502);assert.equal((await r.text()).includes(token),false);
});

test("proxy rejects declared oversize and non-JSON backend responses",async()=>{
  const oversized=new Request("http://localhost:3000/api/visionaudit/audits",{method:"POST",headers:{host:"localhost:3000",origin:"http://localhost:3000","content-type":"application/json","content-length":"65537"},body:"{}"});
  let contacted=false;
  const mock:typeof fetch=async()=>{contacted=true;return new Response("<html>unexpected</html>",{headers:{"content-type":"text/html"}})};
  assert.equal((await proxy(oversized,["audits"],env,mock)).status,413);
  assert.equal(contacted,false);
  const get=new Request("http://localhost:3000/api/visionaudit/capabilities",{headers:{host:"localhost:3000"}});
  assert.equal((await proxy(get,["capabilities"],env,mock)).status,502);
});
test("bounded reader cancels a stalled stream",async()=>{
  let cancelled=false;
  const stream=new ReadableStream<Uint8Array>({cancel(){cancelled=true;}});
  await assert.rejects(limitedBody(stream,1024,5),/timeout/);
  assert.equal(cancelled,true);
});

test("malformed API result and findings fail safely; valid job and page accepted",async()=>{
  const {isJob,isPage,isResults,isCapabilities}=await import("../lib/client.ts");
  assert.equal(isJob({audit_id:"a".repeat(32),state:"completed",observed_files:1,stage:"finalizing",error:null}),true);
  assert.equal(isJob({audit_id:"a".repeat(32),state:"fake"}),false);
  assert.equal(isResults({summary:{coverage:{}}}),false);
  assert.equal(isCapabilities({schema_version:"2.0"}),false);
  assert.equal(isPage({table:"images",columns:["path"],rows:[["x"]],offset:0,next_offset:null}),true);
  assert.equal(isPage({table:"images",columns:["path"],rows:[[{}]],offset:0,next_offset:null}),false);
});
test("long display labels are bounded without changing original evidence",async()=>{
  const {displayText,DISPLAY_TEXT_LIMIT}=await import("../lib/presentation.ts");
  const original="x".repeat(5000);
  assert.equal(displayText("short"),"short");
  assert.equal(displayText(original),"x".repeat(DISPLAY_TEXT_LIMIT)+"… [truncated]");
  assert.equal(original.length,5000);
});
