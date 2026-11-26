(() => {
  const { fields, calculate } = MechanicEconomics;
  const find = id => document.getElementById(id);
  const formatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
  const results = { netCash: "₽", savedHours: "ч", unitCost: "₽", savedMinutes: "мин", laborValue: "₽", cashValue: "₽", calls: "", totalCosts: "₽", breakEven: "отч./мес.", payback: "мес.", firstYear: "₽" };
  fields.forEach((field, index) => {
    const label = document.createElement("label");
    label.textContent = field.label;
    label.title = field.hint;
    const row = document.createElement("span");
    row.className = "inputrow";
    const input = document.createElement("input");
    input.type = "number";
    input.id = field.key;
    input.min = field.min ?? 0;
    if (field.max !== undefined) input.max = field.max;
    input.step = field.integer ? "1" : "any";
    input.required = true;
    input.value = field.initial;
    const unit = document.createElement("span");
    unit.className = "unit";
    unit.textContent = field.unit;
    row.append(input, unit);
    label.append(row);
    find(index < 3 ? "volume" : index < 8 ? "time" : "cost").append(label);
  });
  function refresh() {
    const assumptions = {};
    let invalid = "";
    for (const field of fields) {
      const input = find(field.key);
      assumptions[field.key] = input.valueAsNumber;
      input.setAttribute("aria-invalid", String(!input.validity.valid));
      if (!input.validity.valid && !invalid) invalid = field.label;
    }
    find("error").textContent = invalid ? "Проверьте поле «" + invalid + "»." : "";
    const changed = fields.some(field => field.initial !== assumptions[field.key]);
    find("status").textContent = changed ? "Ваш сценарий · расчёт по введённым данным" : "Пример расчёта · сценарные допущения";
    const data = invalid ? null : calculate(assumptions);
    for (const [key, unit] of Object.entries(results)) {
      const value = data?.[key];
      const missing = key === "unitCost" ? "Нет запросов" : "Не достигается";
      find(key).textContent = invalid ? "—" : value === null ? missing : formatter.format(value) + (unit ? " " + unit : "");
    }
  }
  find("form").addEventListener("submit", event => event.preventDefault());
  find("form").addEventListener("input", refresh);
  find("reset").addEventListener("click", () => {
    fields.forEach(field => { find(field.key).value = field.initial; });
    refresh();
  });
  refresh();
})();
