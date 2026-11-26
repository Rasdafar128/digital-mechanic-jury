const assert = require("node:assert/strict");
const { test } = require("node:test");
const { fields, calculate } = require("./model.js");
const base = Object.fromEntries(fields.map(field => [field.key, field.initial]));
const run = overrides => calculate({ ...base, ...overrides });
const close = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-8, String(actual));

test("buyer pays subscriptions and operator pays hosting", () => {
  const result = run({});
  assert.equal(result.served, 300);
  close(result.averageMinutes, 11);
  close(result.savedHours, 45);
  close(result.cashValue, 20250);
  close(result.subscription, 14500);
  close(result.netCash, 5750);
  close(result.firstYear, 9000);
  close(result.payback, 60000 / 5750);
  close(result.tokensPerSeat, 180000);
  close(result.totalCosts, 3225);
  close(result.contribution, 11275);
  close(result.unitCost, 3225 / 450);
});

test("a quota shortfall is handled manually, charged only within the allowance", () => {
  const result = run({quota: 5999});
  assert.equal(result.limitReports, 1);
  assert.equal(result.served, 5);
  assert.equal(result.fallback, 295);
  close(result.tokensUsed, 15000);
  close(result.averageMinutes, 19.85);
  close(result.tokenCosts, 3.75);
  close(result.cashValue, 337.5);
  close(result.subscription, 14500);
});

test("zero token allowance gives no benefit and one fee per paid seat", () => {
  const result = run({quota: 0, seats:1});
  assert.equal(result.served, 0);
  assert.equal(result.fallback, 60);
  assert.equal(result.averageMinutes, 20);
  assert.equal(result.unitCost, null);
  close(result.netCash, -2900);
});

test("idle subscriptions and GPU hours still generate monthly cash flows", () => {
  const result = run({reports: 0, gpuHours: 720, gpuRate: 16});
  assert.equal(result.averageMinutes, null);
  assert.equal(result.payback, null);
  close(result.totalCosts, 14520);
  close(result.netCash, -14500);
  close(result.contribution, -20);
});

test("zero monetary conversion and waived fees are separate controls", () => {
  const result = run({conversion:0,price:0,deployment:0});
  close(result.cashValue,0);
  close(result.netCash,0);
  assert.equal(result.margin,null);
  assert.equal(result.payback,0);
  assert.ok(result.savedHours > 0);
});

test("rejected drafts add full labor expense", () => {
  const result = run({ accepted:0, conversion:0 });
  close(result.savedHours,-15);
  close(result.averageMinutes,23);
  close(result.cashValue,-13500);
  close(result.netCash,-28000);
});

test("invalid counts, token values and percentages are rejected", () => {
  for (const overrides of [{seats:0.5},{reports:0.5},{accepted:101},{requests:0},{tokens:0},{labor:NaN},{requests:1e308}]) {
    assert.throws(() => run(overrides), RangeError);
  }
});
