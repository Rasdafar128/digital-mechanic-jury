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
  const monthlyCosts = 3000 + 720 * base.gpuRate;
  close(result.totalCosts, monthlyCosts);
  close(result.contribution, 14500 - monthlyCosts);
  close(result.unitCost, monthlyCosts / 450);
  close(result.costPerReport, monthlyCosts / 300);
  assert.equal(result.breakEvenPerSeat, 43);
  assert.equal(result.operatorBreakEvenSeats,7);
});

test("the subscription threshold needs achievable volume inside each seat's quota", () => {
  assert.ok(run({reports:42}).netCash < 0);
  assert.ok(run({reports:43}).netCash >= 0);
  assert.equal(run({quota:42*3000}).breakEvenPerSeat,null);
  assert.equal(run({quota:43*3000}).breakEvenPerSeat,43);
  assert.equal(run({conversion:0}).breakEvenPerSeat,null);
  assert.equal(run({price:0,reports:0}).breakEvenPerSeat,0);
  assert.equal(run({reports:0}).costPerReport,null);
});

test("a quota shortfall is handled manually, charged only within the allowance", () => {
  const result = run({quota: 5999,tokenRate:250});
  assert.equal(result.limitReports, 1);
  assert.equal(result.served, 5);
  assert.equal(result.fallback, 295);
  close(result.tokensUsed, 15000);
  close(result.averageMinutes, 19.85);
  close(result.tokenCosts, 3.75);
  close(result.cashValue, 337.5);
  close(result.subscription, 14500);
});

test("metered API and GPU profiles price the same demand with different costs", () => {
  const api=run({gpuHours:0,gpuRate:0,tokenRate:250});
  close(api.unitCost,3225/450);
  close(api.contribution,11275);
  assert.equal(api.operatorBreakEvenSeats,2);
  assert.equal(run({price:0}).operatorBreakEvenSeats,null);
  assert.equal(run({fixed:0,gpuHours:0,price:0}).operatorBreakEvenSeats,1);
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
