(() => {
  const { fields, calculate } = MechanicEconomics;
  const find = id => document.getElementById(id);
  const formatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
  const results = { netCash: "₽", cashValue: "₽", savedHours: "ч", unitCost: "₽", costPerReport: "₽", breakEvenPerSeat: "отч.", operatorBreakEvenSeats:"мест", laborValue: "₽", calls: "", totalCosts: "₽", payback: "мес.", firstYear: "₽", subscription: "₽", tokenCosts: "₽", contribution: "₽", margin: "%", fallback: "отч." };
  fields.forEach(field => {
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
    find(field.group).append(label);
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
    let data;
    if (!invalid) {
      try {
        data = calculate(assumptions);
      } catch (error) {
        invalid = error.message;
      }
    }
    find("error").textContent = invalid ? "Проверьте значения. " + invalid + "." : "";
    const changed = fields.some(field => field.initial !== assumptions[field.key]);
    find("status").textContent = changed ? "Ваш сценарий · расчёт по введённым данным" : "Пример для пилота · тариф и нагрузка предполагаемые";
    for (const [key, unit] of Object.entries(results)) {
      const value = data?.[key];
      const missing = { unitCost: "Нет запросов", costPerReport: "Нет разборов", breakEvenPerSeat: "Не достигается", operatorBreakEvenSeats:"Не достигается", payback: "Не достигается", margin: "Нет выручки" }[key];
      find(key).textContent = invalid ? "—" : value === null ? missing : formatter.format(value) + (unit ? " " + unit : "");
    }
    find("duration").textContent = data?.averageMinutes != null
      ? formatter.format(data.manualMinutes) + " → " + formatter.format(data.averageMinutes) + " мин" : "—";
    find("tokenUsage").textContent = data ? formatter.format(data.tokensPerSeat) + " / " + formatter.format(assumptions.quota) : "—";
    find("coverage").textContent = data ? formatter.format(data.served) + " из " + formatter.format(data.demand) : "—";
    find("revenue").textContent = find("subscription").textContent;
  }
  find("form").addEventListener("submit", event => event.preventDefault());
  find("form").addEventListener("input", refresh);
  find("use-observed").addEventListener("click", () => {
    find("tokens").value = find("observed-tokens").value;
    refresh();
    find("tokens").focus();
  });
  find("api-example").addEventListener("click", () => {
    find("gpuHours").value=0;
    find("gpuRate").value=0;
    find("tokenRate").value=250;
    refresh();
  });
  find("reset").addEventListener("click", () => {
    fields.forEach(field => { find(field.key).value = field.initial; });
    refresh();
  });
  refresh();
})();
