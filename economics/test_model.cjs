const assert = require("node:assert/strict");
const { test } = require("node:test");
const { fields, calculate } = require("./model.js");
const base = Object.fromEntries(fields.map(field => [field.key, field.initial]));
const run = overrides => calculate({ ...base, ...overrides });
const close = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-8, String(actual));

test("monthly pilot estimate and first-year deployment costs", () => {
  const result = run({});
  close(result.savedHours, 45);
  close(result.netCash, 17025);
  close(result.firstYear, 144300);
  close(result.unitCost, 3225 / 450);
  assert.equal(result.breakEven, 45);
});

test("charges fixed GPU rental during idle periods and defines zero-volume metrics", () => {
  const result = run({ reports: 0, gpuHours: 720, gpuRate: 16 });
  assert.equal(result.calls, 0);
  assert.equal(result.unitCost, null);
  assert.equal(result.payback, null);
  close(result.totalCosts, 14520);
  close(result.netCash, -14520);
});

test("rejected drafts increase effort even when avoided overtime has zero value", () => {
  const result = run({ accepted: 0, conversion: 0 });
  close(result.savedHours, -15);
  close(result.cashValue, -13500);
  assert.equal(result.breakEven, null);
});

test("released capacity becomes a cash benefit only at the specified conversion", () => {
  const result = run({ conversion: 0, deployment: 0 });
  assert.ok(result.savedHours > 0);
  close(result.netCash, -3225);
  close(result.payback, 0);
});

test("rejects invalid input and fractional absolute counts", () => {
  for (const overrides of [{ reports: 0.5 }, { accepted: 101 }, { requests: 0 }, { labor: NaN }]) {
    assert.throws(() => run(overrides), RangeError);
  }
});
