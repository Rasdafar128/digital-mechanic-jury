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

  const { engines, summarizePilot } = MechanicEconomics;
  const storageKey = "digital-mechanic.pilot.v1";
  const outcomes = { accepted: "принят", rejected: "отклонён" };
  for (const engine of engines) find("pilot-engine").add(new Option(engine, engine));
  for (let n = 1; n <= 14; n++) {
    const code = "F" + String(n).padStart(2, "0");
    find("pilot-fault").add(new Option(code, code));
  }
  let pairs = [];
  try {
    const stored = JSON.parse(sessionStorage.getItem(storageKey) || "[]");
    summarizePilot(stored);
    pairs = stored;
  } catch {
    find("pilot-storage").textContent = "Не удалось загрузить сохранённые записи. Скачайте новые замеры перед закрытием вкладки.";
  }
  function renderPilot() {
    const totals = summarizePilot(pairs);
    const minutes = value => formatter.format(value) + " мин";
    const difference = totals.saved < 0
      ? "Дополнительно затрачено " + minutes(-totals.saved)
      : "Сэкономлено " + minutes(totals.saved);
    find("pilot-summary").textContent = totals.count
      ? `Пар замеров — ${totals.count}, черновиков принято — ${totals.accepted}, отклонено — ${totals.rejected}. Вручную ${minutes(totals.manual)}, с помощником ${minutes(totals.assisted)}. ${difference}.`
      : "Замеров пока нет.";
    find("pilot-download").disabled = !totals.count;
    const list = find("pilot-rows");
    list.replaceChildren();
    pairs.forEach((pair, index) => {
      const item = document.createElement("li");
      item.textContent = `${pair.engine} · ${pair.fault} · ${minutes(pair.manual)} → ${minutes(pair.assisted)} · ${outcomes[pair.outcome]}`;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Удалить";
      remove.setAttribute("aria-label", "Удалить пару " + (index + 1));
      remove.addEventListener("click", () => {
        pairs.splice(index, 1);
        savePilot();
        (list.children[Math.min(index, pairs.length - 1)]?.querySelector("button") || find("pilot-engine")).focus();
      });
      item.append(remove);
      list.append(item);
    });
  }
  function savePilot() {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(pairs));
    } catch {
      find("pilot-storage").textContent = "Браузер не сохранил последние изменения. Скачайте CSV до обновления страницы.";
    }
    renderPilot();
  }
  find("pilot-form").addEventListener("submit", event => {
    event.preventDefault();
    const pair = {
      engine: find("pilot-engine").value, fault: find("pilot-fault").value,
      manual: find("pilot-manual").valueAsNumber, assisted: find("pilot-assisted").valueAsNumber,
      outcome: find("pilot-outcome").value
    };
    const updated = [...pairs, pair];
    try {
      summarizePilot(updated);
    } catch (error) {
      find("pilot-summary").textContent = error.message;
      return;
    }
    pairs = updated;
    savePilot();
    for (const field of ["pilot-manual", "pilot-assisted", "pilot-outcome"]) find(field).value = "";
    find("pilot-manual").focus();
  });
  find("pilot-download").addEventListener("click", () => {
    const rows = [["Пара", "Двигатель", "Тип отклонения", "Вручную, мин", "С помощником, мин", "Черновик"]];
    const decimal = value => String(value).replace(".", ",");
    pairs.forEach((pair, index) => rows.push([
      index + 1, pair.engine, pair.fault, decimal(pair.manual), decimal(pair.assisted), outcomes[pair.outcome]
    ]));
    const data = "\uFEFF" + rows.map(row => row.join(";")).join("\r\n") + "\r\n";
    const url = URL.createObjectURL(new Blob([data], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "digital-mechanic-pilot.csv";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  renderPilot();
})();
