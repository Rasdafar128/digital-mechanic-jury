/* Each paid seat has a separate monthly token allowance; demand is per mechanic. */
const MechanicEconomics = (() => {
  const fields = [
    { key: "seats", group: "tariff", label: "Механики с подпиской", unit: "мест", initial: 5, min: 1, integer: true, hint: "Одно оплачиваемое место на одного механика." },
    { key: "price", group: "tariff", label: "Цена подписки на механика", unit: "₽/мес.", initial: 2900, hint: "Предложение для обсуждения с заказчиком. Без доплат за превышение." },
    { key: "quota", group: "tariff", label: "Месячная квота одного механика", unit: "токенов", initial: 250000, integer: true, hint: "Лимит входных и выходных токенов отдельного места. Остаток у коллег не используется." },
    { key: "reports", group: "volume", label: "Отчёты на одного механика", unit: "шт./мес.", initial: 60, integer: true, hint: "Сценарий предполагает одинаковую нагрузку на каждое место." },
    { key: "requests", group: "volume", label: "Вызовы на один отчёт", unit: "запр./отчёт", initial: 1.5, min: 1, hint: "Среднее число вызовов анализа и чата, включая ошибки и повторы." },
    { key: "tokens", group: "volume", label: "Средний расход на вызов", unit: "токенов", initial: 2000, min: 1, hint: "Входные и выходные токены. Для оценки возьмите среднее из журнала usage LLM." },
    { key: "accepted", group: "time", label: "Заявки, принятые механиком", unit: "%", initial: 80, max: 100, hint: "Доля заявок с помощником, принятых после проверки." },
    { key: "manual", group: "time", label: "Ручная процедура", unit: "мин/отчёт", initial: 20, hint: "От получения ML-отчёта до готовой заявки, включая поиск и проверку." },
    { key: "assisted", group: "time", label: "Принятая заявка с помощником", unit: "мин/отчёт", initial: 8, hint: "Время механика на полный цикл с проверкой и правками." },
    { key: "retry", group: "time", label: "Дополнительное время при отказе", unit: "мин/отчёт", initial: 3, hint: "При отказе механик тратит это время, затем проходит ручную процедуру." },
    { key: "labor", group: "time", label: "Час оплачиваемого труда", unit: "₽/час", initial: 900, hint: "Выплаты за оплачиваемый час по данным предприятия. Ставка и денежный эффект должны иметь одинаковый состав ФОТ." },
    { key: "conversion", group: "time", label: "Оплачиваемая доля сэкономленных часов", unit: "%", initial: 50, max: 100, hint: "Доля высвобождённого времени, которая фактически сократит оплату, например сверхурочных. При фиксированном ФОТ укажите 0%." },
    { key: "deployment", group: "time", label: "Разовые затраты покупателя", unit: "₽", initial: 60000, hint: "Допущение: 40 часов интеграции и обучения по 1500 ₽ за час." },
    { key: "fixed", group: "cost", label: "Хостинг и сопровождение", unit: "₽/мес.", initial: 3000, hint: "CPU-стенд, диски, сеть и поддержка в месяц для выбранной группы мест." },
    { key: "gpuHours", group: "cost", label: "Аренда GPU с простоем", unit: "час/мес.", initial: 0, hint: "Все оплаченные часы аренды оператором." },
    { key: "gpuRate", group: "cost", label: "Стоимость часа GPU", unit: "₽/час", initial: 0, hint: "Тариф из счёта поставщика, пересчитанный в рубли." },
    { key: "tokenRate", group: "cost", label: "Расходы на токены API", unit: "₽/1 млн", initial: 250, hint: "Сценарный смешанный тариф на вход и выход. При инференсе на собственном GPU укажите 0, если других платных API нет." }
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
      margin: subscription > 0 ? 100 * contribution / subscription : null
    };
    if (Object.values(result).some(value => value !== null && !Number.isFinite(value))) {
      throw new RangeError("Параметры превышают диапазон расчёта");
    }
    return result;
  }
  return { fields, calculate };
})();
if (typeof module !== "undefined") module.exports = MechanicEconomics;
