import assert from "node:assert/strict";
import test from "node:test";
import { eraPanel } from "../web/eras.js";
import { settlementAt } from "../web/history.js";
import { customsPanel, learnVocabulary } from "../web/vocabulary.js";

test("new customs use the streamed vocabulary while earlier frames retain their own customs", () => {
  const schema = { dimensions: [{ name: "tool_craft", values: ["flint"] }] };
  const vocabulary = new Map();
  learnVocabulary(vocabulary, [{ dimension: "tool_craft", id: 7, label: "tempered bronze" }]);
  assert.match(customsPanel(schema, [7], vocabulary), /tempered bronze/);
  assert.match(customsPanel(schema, [0], vocabulary), /flint/);
  assert.doesNotMatch(customsPanel(schema, [0], vocabulary), /bronze/);
  assert.match(customsPanel(schema, [9], vocabulary), /tool_craft#9/);
});

test("streamed custom labels remain escaped text", () => {
  const schema = { dimensions: [{ name: "tool_craft", values: [] }] };
  const vocabulary = new Map();
  learnVocabulary(vocabulary, [{ dimension: "tool_craft", id: 7, label: "<img src=x>" }]);
  const html = customsPanel(schema, [7], vocabulary);
  assert.match(html, /&lt;img src=x&gt;/);
  assert.doesNotMatch(html, /<img/);
});

const settlement = {
  id: 7,
  era: {
    tier: 1,
    name: "age of kilns",
    crafts: [
      { dimension: "tool_craft", variant: 5, tier: 3 },
      { dimension: "watercraft", variant: 3, tier: 1 },
    ],
  },
};
const history = [
  { year: 12, from: 0, to: 1, from_name: "mudbrick age", to_name: "age of kilns", dimension: "watercraft" },
  { year: 24, from: 1, to: 0, from_name: "age of kilns", to_name: "mudbrick age", dimension: "watercraft" },
  { year: 36, from: 0, to: 1, from_name: "mudbrick age", to_name: "age of kilns", dimension: "tool_craft" },
];

test("a settlement has no visible record before it is founded", () => {
  const frames = [
    { year: 0, settlements: [] },
    { year: 12, settlements: [{ ...settlement, founded: 12 }] },
    { year: 24, settlements: [] },
  ];
  assert.equal(settlementAt(frames, 7, 0), null);
  assert.equal(settlementAt(frames, 7, 1).founded, 12);
  assert.equal(settlementAt(frames, 7, 2).era.name, "age of kilns");
});

test("the settlement panel names its age and the crafts supporting it", () => {
  const html = eraPanel(settlement, history, 12);
  assert.match(html, /age of kilns/);
  assert.match(html, /tool craft/);
  assert.match(html, /watercraft/);
  assert.match(html, /tier 3/);
  assert.match(html, /tier 1/);
  assert.match(html, /least advanced dominant craft/i);
});

test("replay shows only changes at or before the displayed frame's year", () => {
  const html = eraPanel(settlement, history, 12);
  assert.match(html, /year 12/);
  assert.doesNotMatch(html, /year 24|year 36/);
  assert.match(html, /entered age of kilns/);
  assert.doesNotMatch(eraPanel(settlement, history, 11), /year 12/);
});

test("loss is described as a regression and later recovery is retained", () => {
  const html = eraPanel(settlement, history, 40);
  assert.match(html, /year 24.*fell back to mudbrick age/);
  assert.match(html, /year 36.*entered age of kilns/);
});

test("the history states its limits instead of claiming no earlier changes ever happened", () => {
  assert.match(eraPanel(settlement, [], 900), /no age changes in the available history/i);
});

test("legacy snapshots and disabled advancement do not invent an age", () => {
  assert.equal(eraPanel({ id: 7 }, [], 0), "");
  assert.equal(eraPanel({ id: 7, era: null }, [], 0), "");
});

test("config and event names remain text, including markup characters", () => {
  const html = eraPanel({
    id: 7,
    era: { tier: 0, name: '<img src=x onerror="bad()">', crafts: [{ dimension: 'rock_&_reed', tier: 0 }] },
  }, [{ ...history[0], to_name: '<script>bad()</script>', dimension: '<b>craft</b>' }], 12);
  assert.doesNotMatch(html, /<img|<script>|<b>craft/);
  assert.match(html, /&lt;img/);
  assert.match(html, /rock &amp; reed/);
  assert.match(html, /&lt;script&gt;/);
});
