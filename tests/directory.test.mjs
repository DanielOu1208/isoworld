import assert from "node:assert/strict";
import test from "node:test";
import snapshot from "../cities/index.json" with { type: "json" };
import { listings, page } from "../web/world/directory.mjs";
import worker from "../web/world/worker.mjs";

const area = (area,state,contributor,issue) => ({area,state,contributor,issue});
const example = { city:"sample-city", name:"Sample", camera:[49,-123], areas:[area("centre","claimed","one",99)] };

test("directory follows area publication and keeps distinct artist credits", () => {
  const city=structuredClone(example), registry={cities:[city]};
  assert.ok(!listings(registry).live.some(c => c.id === city.city));
  city.areas[0].state="pilot-approved";
  assert.equal(listings(registry).pilots[0].areas[0].issue,99);
  city.areas[0].state="published";
  city.areas.push(area("harbour","published","two",100),area("park","claimed","three",101));
  const {live,pilots}=listings(registry);
  assert.equal(pilots.length,0);
  const entry = live.find(c => c.id === city.city);
  assert.equal(entry.credit,"@one, @two");assert.equal(entry.scope,"centre · harbour");
  assert.equal(entry.image,"https://sample-city.isoworld.xyz/directory.webp");
  city.name='Test & "city"';
  assert.match(page(registry),/Test &amp; &quot;city&quot;/);
});

test("worker preserves arbitrary viewer options and legacy paths",async()=>{
  for(const path of ["/classic.html?traffic=main","/?nomask=1","/tiles/x.pack","/?utm_medium=social&pin=metalab"]){
    const res=await worker.fetch(new Request("https://isoworld.xyz"+path),{});
    assert.equal(res.status,302);assert.equal(res.headers.get("Location"),"https://vancouver.isoworld.xyz"+path);
  }
});

test("registry outage serves working HTML links without client-side JavaScript",async t=>{
  t.mock.method(globalThis,"fetch",async()=>{throw Error("offline");});
  const res=await worker.fetch(new Request("https://isoworld.xyz/?utm_medium=social"),{});
  assert.equal(res.status,200);assert.equal(await res.text(),page(snapshot));
});


test("the globe includes the independently published Narita airport", () => {
  const html = page({cities: []});
  assert.match(html, /href="https:\/\/nrt\.isoworld\.xyz\/" data-city="nrt" data-lat="35.769" data-lon="140.389"/);
});
