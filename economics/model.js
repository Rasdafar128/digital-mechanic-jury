/* Each paid seat has a separate monthly token allowance; demand is per mechanic. */
const MechanicEconomics = (() => {
  // Vast instance 62687757, quoted total USD/hour. Bank of Russia, 26 Nov 2026.
  const hardware = { usdPerHour: 0.24956293520414455, rubPerUsd: 82.3130 };
  const fields = [
    { key: "seats", group: "tariff", label: "Механики с подпиской", unit: "мест", initial: 5, min: 1, integer: true, hint: "Одно оплачиваемое место на одного механика." },
    { key: "price", group: "tariff", label: "Цена подписки на механика", unit: "₽/мес.", initial: 2900, hint: "Предложение для обсуждения с заказчиком. Без доплат за превышение." },
    { key: "quota", group: "tariff", label: "Месячная квота одного механика", unit: "токенов", initial: 250000, integer: true, hint: "Лимит входных и выходных токенов отдельного места. Остаток у коллег не используется." },
    { key: "reports", group: "volume", label: "Разборы отклонений на механика", unit: "шт./мес.", initial: 60, integer: true, hint: "Учитываются только отчёты, по которым механик вручную готовил бы заявку. Нормы и повторные записи исключаются." },
    { key: "requests", group: "volume", label: "Запросы пользователя на один разбор", unit: "запр./отчёт", initial: 1.5, min: 1, hint: "Среднее число пользовательских обращений, включая повторы. Внутри одного обращения агент может вызвать модель несколько раз." },
    { key: "tokens", group: "volume", label: "Плановый расход на запрос пользователя", unit: "токенов", initial: 2000, min: 1, hint: "Допущение для квоты. Сложите входные и выходные токены по всем шагам обращения, затем усредните по выборке." },
    { key: "accepted", group: "time", label: "Заявки, принятые механиком", unit: "%", initial: 80, max: 100, hint: "Доля заявок с помощником, принятых после проверки." },
    { key: "manual", group: "time", label: "Ручная процедура", unit: "мин/отчёт", initial: 20, hint: "От получения ML-отчёта до готовой заявки, включая поиск и проверку." },
    { key: "assisted", group: "time", label: "Принятая заявка с помощником", unit: "мин/отчёт", initial: 8, hint: "Время механика на полный цикл с проверкой и правками." },
    { key: "retry", group: "time", label: "Дополнительное время при отказе", unit: "мин/отчёт", initial: 3, hint: "При отказе механик тратит это время, затем проходит ручную процедуру." },
    { key: "labor", group: "time", label: "Час оплачиваемого труда", unit: "₽/час", initial: 900, hint: "Выплаты за оплачиваемый час по данным предприятия. Ставка и денежный эффект должны иметь одинаковый состав ФОТ." },
    { key: "conversion", group: "time", label: "Оплачиваемая доля сэкономленных часов", unit: "%", initial: 50, max: 100, hint: "Доля высвобождённого времени, которая фактически сократит оплату, например сверхурочных. При фиксированном ФОТ укажите 0%." },
    { key: "deployment", group: "time", label: "Разовые затраты покупателя", unit: "₽", initial: 60000, hint: "Допущение: 40 часов интеграции и обучения по 1500 ₽ за час." },
    { key: "fixed", group: "cost", label: "Хостинг и сопровождение", unit: "₽/мес.", initial: 3000, hint: "CPU-стенд, диски, сеть и поддержка в месяц для выбранной группы мест." },
    { key: "gpuHours", group: "cost", label: "Аренда GPU с простоем", unit: "час/мес.", initial: 720, hint: "Сценарий круглосуточной аренды на 30 дней. Укажите фактические оплаченные часы за период." },
    { key: "gpuRate", group: "cost", label: "Стоимость часа GPU", unit: "₽/час", initial: +(hardware.usdPerHour * hardware.rubPerUsd).toFixed(6), hint: "Полный тариф RTX 5060 Ti в Vast.ai, 0,2495629352 $/ч при курсе ЦБ 82,3130 ₽/$ от 26.11.2026." },
    { key: "tokenRate", group: "cost", label: "Расходы на токены API", unit: "₽/1 млн", initial: 0, hint: "Самостоятельный инференс на арендованном GPU. Для платного API введите средневзвешенную цену входных и выходных токенов." }
  ];
  function calculate(input) {
    for (const field of fields) {
      const value = input[field.key];
      if (!Number.isFinite(value) || value < (field.min ?? 0) ||
          value > (field.max ?? Infinity) || (field.integer && !Number.isSafeInteger(value))) {
        throw new RangeError(field.label);
      }
    }
    const tokenCostPerReport = input.requests * input.tokens;
    const limitReports = Math.floor(input.quota / tokenCostPerReport);
    const servedPerSeat = Math.min(input.reports, limitReports);
    const served = servedPerSeat * input.seats;
    const demand = input.reports * input.seats;
    const fallback = demand - served;
    const calls = served * input.requests;
    const tokensUsed = served * tokenCostPerReport;
    const subscription = input.seats * input.price;
    const acceptedShare = input.accepted / 100;
    const savedPerServed = acceptedShare * (input.manual - input.assisted) - (1 - acceptedShare) * input.retry;
    const savedHours = served * savedPerServed / 60;
    const laborValue = savedHours * input.labor;
    const cashValue = laborValue < 0 ? laborValue : laborValue * input.conversion / 100;
    const netCash = cashValue - subscription;
    const fixedCosts = input.fixed + input.gpuHours * input.gpuRate;
    const tokenCosts = tokensUsed * input.tokenRate / 1000000;
    const totalCosts = fixedCosts + tokenCosts;
    const contribution = subscription - totalCosts;
    const contributionPerSeat = input.price - tokenCosts / input.seats;
    let operatorBreakEvenSeats = null;
    if (contributionPerSeat > 0) {
      operatorBreakEvenSeats = Math.max(1, Math.ceil(fixedCosts / contributionPerSeat));
    } else if (contributionPerSeat === 0 && fixedCosts === 0) {
      operatorBreakEvenSeats = 1;
    }
    const cashPerServed = savedPerServed * input.labor / 60 * input.conversion / 100;
    let breakEvenPerSeat = null;
    if (input.price === 0) {
      breakEvenPerSeat = 0;
    } else if (cashPerServed > 0) {
      const requiredReports = Math.ceil(input.price / cashPerServed);
      if (requiredReports <= limitReports) breakEvenPerSeat = requiredReports;
    }
    const result = {
      demand, limitReports, served, fallback, calls, tokensUsed,
      tokensPerSeat: servedPerSeat * tokenCostPerReport,
      servedPerSeat, subscription,
      manualMinutes: input.manual,
      averageMinutes: demand > 0 ? input.manual - savedHours * 60 / demand : null,
      savedHours, laborValue, cashValue, netCash,
      firstYear: 12 * netCash - input.deployment,
      payback: input.deployment === 0 ? 0 : netCash > 0 ? input.deployment / netCash : null,
      fixedCosts, tokenCosts, totalCosts, contribution,
      unitCost: calls > 0 ? totalCosts / calls : null,
      costPerReport: served > 0 ? totalCosts / served : null,
      operatorBreakEvenSeats, breakEvenPerSeat,
      margin: subscription > 0 ? 100 * contribution / subscription : null
    };
    if (Object.values(result).some(value => value !== null && !Number.isFinite(value))) {
      throw new RangeError("Параметры превышают диапазон расчёта");
    }
    return result;
  }
  const engines = ["ЯМЗ-236М2", "ЯМЗ-536", "ЗМЗ-5234.10", "ЗМЗ-40904.10", "ЗМЗ-40905.10"];
  function summarizePilot(pairs) {
    if (!Array.isArray(pairs)) throw new RangeError("Ожидается список пар замеров.");
    let manual = 0, assisted = 0, accepted = 0;
    for (const pair of pairs) {
      if (!pair || !engines.includes(pair.engine) || typeof pair.fault !== "string" || !/^F(0[1-9]|1[0-4])$/.test(pair.fault) ||
          !["accepted", "rejected"].includes(pair.outcome) ||
          ![pair.manual, pair.assisted].every(minutes => Number.isFinite(minutes) && minutes >= 0)) {
        throw new RangeError("Проверьте модель двигателя, тип отклонения, результат и время.");
      }
      manual += pair.manual;
      assisted += pair.assisted;
      if (pair.outcome === "accepted") accepted++;
    }
    if (!Number.isFinite(manual) || !Number.isFinite(assisted)) throw new RangeError("Суммарное время слишком велико.");
    return { count: pairs.length, accepted, rejected: pairs.length - accepted, manual, assisted, saved: manual - assisted };
  }
  return { fields, calculate, engines, summarizePilot };
})();
if (typeof module !== "undefined") module.exports = MechanicEconomics;
