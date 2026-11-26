/* A report is one engine case. A request is one completed or attempted analysis call. */
const MechanicEconomics = (() => {
  const fields = [
    { key: "reports", label: "ML-отчёты в обработке", unit: "отчётов/мес.", initial: 300, integer: true, hint: "Число уникальных отчётов о ДВС, поступающих в обработку за месяц." },
    { key: "requests", label: "Запросы на один отчёт", unit: "запр./отчёт", initial: 1.5, min: 1, hint: "Учитываются повторные вызовы, ошибки и повторная генерация." },
    { key: "accepted", label: "Заявки, принятые инженером", unit: "%", initial: 80, max: 100, hint: "Доля отчётов, по которым инженер принял подготовленную заявку после проверки." },
    { key: "manual", label: "Ручная подготовка заявки", unit: "мин/отчёт", initial: 20, hint: "Чтение ML-отчёта, поиск в руководстве, подготовка и проверка заявки." },
    { key: "assisted", label: "Принятая заявка с помощником", unit: "мин/отчёт", initial: 8, hint: "Полное время инженера, включая поиск, проверку и правки." },
    { key: "retry", label: "Потери при возврате к ручной работе", unit: "мин/отчёт", initial: 3, hint: "Дополнительное время сверх обычной ручной обработки при отклонении заявки." },
    { key: "labor", label: "Полная стоимость часа инженера", unit: "₽/час", initial: 900, hint: "Оплата труда и начисления на один продуктивный час." },
    { key: "conversion", label: "Доля времени с денежным эффектом", unit: "%", initial: 50, max: 100, hint: "Например, доля высвобождённых часов, которые замещают оплачиваемые переработки." },
    { key: "fixed", label: "Хостинг и сопровождение", unit: "₽/мес.", initial: 3000, hint: "CPU-стенд, диски, сеть и ежемесячная поддержка. GPU учитывается ниже." },
    { key: "gpuHours", label: "Оплачиваемое время GPU", unit: "час/мес.", initial: 0, hint: "Все оплаченные часы аренды, включая ожидание запросов." },
    { key: "gpuRate", label: "Тариф GPU", unit: "₽/час", initial: 0, hint: "Тариф по счёту поставщика, пересчитанный в рубли." },
    { key: "variable", label: "Дополнительные затраты на вызов", unit: "₽/запр.", initial: 0.5, hint: "Внешний API или платные операции сверх аренды. Уже включённые расходы исключите." },
    { key: "deployment", label: "Разовое внедрение", unit: "₽", initial: 60000, hint: "Пример: 40 часов настройки доступа, загрузки руководств, установки и обучения по 1500 ₽/час. Замените сметой пилота." }
  ];

  function calculate(input) {
    for (const field of fields) {
      const value = input[field.key];
      if (!Number.isFinite(value) || value < (field.min ?? 0) ||
          value > (field.max ?? Infinity) || (field.integer && !Number.isInteger(value))) {
        throw new RangeError(field.label);
      }
    }
    const acceptedShare = input.accepted / 100;
    const savedMinutes = acceptedShare * (input.manual - input.assisted) - (1 - acceptedShare) * input.retry;
    const savedHours = savedMinutes * input.reports / 60;
    const laborValue = savedHours * input.labor;
    const realizedPerReport = savedMinutes * input.labor / 60 * (savedMinutes < 0 ? 1 : input.conversion / 100);
    const calls = input.reports * input.requests;
    const fixedCosts = input.fixed + input.gpuHours * input.gpuRate;
    const totalCosts = fixedCosts + calls * input.variable;
    const marginPerReport = realizedPerReport - input.requests * input.variable;
    const netCash = realizedPerReport * input.reports - totalCosts;
    return {
      savedMinutes, savedHours, laborValue, calls, fixedCosts, totalCosts,
      cashValue: realizedPerReport * input.reports,
      netCash,
      firstYear: 12 * netCash - input.deployment,
      payback: input.deployment === 0 ? 0 : netCash > 0 ? input.deployment / netCash : null,
      unitCost: calls > 0 ? totalCosts / calls : null,
      breakEven: marginPerReport > 0 ? Math.ceil(fixedCosts / marginPerReport) :
        fixedCosts === 0 && marginPerReport === 0 ? 0 : null
    };
  }
  return { fields, calculate };
})();
if (typeof module !== "undefined") module.exports = MechanicEconomics;
