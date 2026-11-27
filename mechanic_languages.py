"""Fixed multilingual maintenance phrases. Unknown source material is shown in Russian."""
import re

LANGUAGES = ("ru", "tg", "uz", "hi")
CHECK_MODEL = "Сверьте модель и модификацию двигателя с паспортом машины."
SAVE = "Запишите результаты проверки и укажите страницу руководства в заявке на дефектовку."
NEED_MANUAL = "Добавьте страницу руководства для модели двигателя и повторите разбор."
COLD = "Впуск: 0,30–0,40 мм. Выпуск: 0,40–0,50 мм. Для регулировки двигатель должен быть холодным или остановленным не менее часа."
MISSING = "В доступных руководствах для этого двигателя подтверждение не найдено."
FIELD_CHECK = "Для дефектовки сверьте обозначение узла на машине с документацией изготовителя на эту модификацию."
TOW_DECISION = "Данных для решения о перегоне своим ходом недостаточно. Зафиксируйте результат дефектовки узла перед решением о перегоне."
SHIFT_DECISION = ("По акустической записи нельзя определить, можно ли продолжать работу до конца смены. "
                  "До решения о дальнейшей эксплуатации проверьте указанный в отчёте узел на машине и зафиксируйте результат осмотра.")
CLARIFY_GAP = "Уточните узел и детали, между которыми измеряете зазор. Это поможет выбрать норматив из руководства."
CLARIFY_TORQUE = "Какой крепёж затягиваете и в каком узле? У разных соединений одного двигателя разные моменты затяжки."
RELEASE_DECISION = "Одной акустической проверки недостаточно для выпуска машины на линию. Решение принимает механик после осмотра."
SUPPLIER_LOOKUP = "Цену и наличие детали уточните у поставщика. Для запроса укажите модель двигателя и каталожный номер детали."

# Values are Tajik, Uzbek (Latin) and Hindi, in that order. All numeric values and
# equipment designations remain unchanged. Keys are the exact authored source text.
PHRASES = {
    RELEASE_DECISION: (
        "Барои ба хатсайр баровардани мошин танҳо санҷиши садои муҳаррик кофӣ нест. Механик пас аз муоина қарор қабул мекунад.",
        "Mashinani yo‘lga chiqarish uchun dvigatel tovushini tekshirishning o‘zi yetarli emas. Qarorni mexanik ko‘rikdan keyin qabul qiladi.",
        "वाहन को रूट पर भेजने का निर्णय केवल इंजन की आवाज़ की जाँच से नहीं लिया जा सकता। निरीक्षण के बाद मैकेनिक निर्णय लेता है।"),
    SUPPLIER_LOOKUP: (
        "Нарх ва мавҷудияти қисмро аз таъминкунанда пурсед. Модели муҳаррик ва рақами каталогии қисмро нишон диҳед.",
        "Detalning narxi va mavjudligini yetkazib beruvchidan so‘rang. Dvigatel modeli va detalning katalog raqamini ko‘rsating.",
        "पुर्ज़े की कीमत और उपलब्धता आपूर्तिकर्ता से पूछें। इंजन का मॉडल और पुर्ज़े का कैटलॉग नंबर बताएं।"),
    CLARIFY_TORQUE: (
        "Кадом пайвасткунакро дар кадом гиреҳ маҳкам мекунед? Пайвастҳои гуногуни як муҳаррик моментҳои гуногуни маҳкамкунӣ доранд.",
        "Qaysi uzelda qaysi mahkamlagichni tortyapsiz? Bitta dvigatelning turli birikmalari uchun tortish momentlari har xil.",
        "आप किस हिस्से में कौन-सा बोल्ट या नट कस रहे हैं? एक ही इंजन के अलग-अलग जोड़ों के लिए कसने का टॉर्क अलग होता है।"),
    CLARIFY_GAP: (
        "Гиреҳ ва қисмҳоеро, ки фосилаи байни онҳоро чен мекунед, муайян кунед. Ин ба интихоби меъёр аз дастур кумак мекунад.",
        "Qaysi uzelda va qaysi detallar orasidagi tirqishni o‘lchayotganingizni aniqlashtiring. Bu qo‘llanmadagi tegishli me’yorni tanlashga yordam beradi.",
        "बताएँ कि किस तंत्र में किन पुर्जों के बीच का अंतर माप रहे हैं। इससे मैनुअल में सही मान चुनने में मदद मिलेगी।"),
    "Повторите запись двигателя и запустите проверку снова.": (
        "Садои муҳаррикро дубора сабт кунед ва санҷишро аз нав оғоз намоед.",
        "Dvigatel ovozini qayta yozib oling va tekshiruvni yana boshlang.",
        "इंजन की आवाज़ दोबारा रिकॉर्ड करें और जाँच फिर से शुरू करें।"),
    "Продолжайте эксплуатацию в штатном режиме.": (
        "Истифодаро ба таври муқаррарӣ идома диҳед.",
        "Odatdagi tartibda foydalanishni davom ettiring.",
        "सामान्य रूप से संचालन जारी रखें।"),
    FIELD_CHECK: (
        "Барои муайян кардани нуқсон нишонаи узелро дар мошин бо ҳуҷҷатҳои истеҳсолкунанда барои ҳамин навъ муқоиса кунед.",
        "Nuqsonni aniqlash uchun mashinadagi uzel belgisini shu modifikatsiyaga tegishli ishlab chiqaruvchi hujjatlari bilan solishtiring.",
        "खराबी की जाँच के लिए वाहन पर अंकित पुर्ज़े की पहचान उसके वेरिएंट के निर्माता दस्तावेज़ से मिलाएँ।"),
    TOW_DECISION: (
        "Барои қарор дар бораи бо қувваи худ рондани мошин маълумот намерасад. Пеш аз қарор натиҷаи санҷиши узелро сабт кунед.",
        "Avtomobilni oʻz yurishida olib borishga doir qaror uchun maʼlumot yetarli emas. Qaror qabul qilishdan oldin uzel tekshiruvi natijasini qayd eting.",
        "वाहन को स्वयं चलाकर ले जाने का निर्णय लेने के लिए जानकारी अपर्याप्त है। निर्णय से पहले पुर्ज़े की जाँच का परिणाम दर्ज करें।"),
    SHIFT_DECISION: (
        "Аз сабти садо муайян кардан мумкин нест, ки корро то охири баст идома додан мумкин аст ё не. Пеш аз қарор узели дар ҳисобот зикршударо дар мошин санҷед ва натиҷаро сабт кунед.",
        "Ovoz yozuviga qarab smena oxirigacha ishlash mumkinligini aniqlab boʻlmaydi. Qarordan oldin hisobotdagi uzelni mashinada tekshiring va natijani qayd eting.",
        "केवल ध्वनि रिकॉर्डिंग से तय नहीं किया जा सकता कि शिफ्ट के अंत तक काम जारी रखा जा सकता है या नहीं। निर्णय से पहले वाहन पर रिपोर्ट में बताए गए पुर्ज़े की जाँच करें और परिणाम दर्ज करें।"),
    "При потере мощности проверить подачу топлива, угол опережения впрыскивания и состояние форсунок. Описанные причины требуют проверки.": (
        "Ҳангоми кам шудани иқтидор таъминоти сӯзишворӣ, кунҷи пешакии пошиш ва ҳолати форсункаҳоро санҷед. Сабабҳои зикршуда бояд санҷида шаванд.",
        "Quvvat pasayganda yonilgʻi uzatilishini, purkashning ilgarilatish burchagini va forsunkalar holatini tekshiring. Koʻrsatilgan sabablar tekshiruvni talab qiladi.",
        "शक्ति कम होने पर ईंधन आपूर्ति, इंजेक्शन एडवांस कोण और इंजेक्टरों की स्थिति जाँचें। इन संभावित कारणों की पुष्टि जाँच से करें।"),
    "Ранний впрыск может вызывать стук двигателя. Руководство указывает регулировку угла опережения впрыскивания.": (
        "Пошиши бармаҳал метавонад боиси тақ-тақи муҳаррик гардад. Дар дастур танзими кунҷи пешакии пошиш зикр шудааст.",
        "Erta purkash dvigatelda taqillashga sabab boʻlishi mumkin. Qoʻllanmada purkashning ilgarilatish burchagini sozlash koʻrsatilgan.",
        "समय से पहले ईंधन इंजेक्शन होने से इंजन में खटखटाहट हो सकती है। निर्देशिका में इंजेक्शन एडवांस कोण के समायोजन का उल्लेख है।"),
    "При обслуживании или замене хотя бы одной форсунки все регулируют на 22,6+0,8 МПа. Эксплуатационный предел снижения давления начала впрыскивания — 18,1 МПа.": (
        "Ҳангоми хизматрасонӣ ё иваз кардани ҳадди ақал як форсунка ҳамаи форсункаҳоро ба 22,6+0,8 МПа танзим мекунанд. Ҳадди поёнии фишори оғози пошиш ҳангоми истифода 18,1 МПа аст.",
        "Kamida bitta forsunkaga xizmat koʻrsatilganda yoki u almashtirilganda barcha forsunkalar 22,6+0,8 МПа ga sozlanadi. Ishlatish paytida purkash boshlanishi bosimining quyi chegarasi 18,1 МПа.",
        "एक भी इंजेक्टर की सर्विस या बदली होने पर सभी इंजेक्टर 22,6+0,8 МПа पर सेट किए जाते हैं। संचालन के दौरान इंजेक्शन शुरू होने के दबाव की निचली सीमा 18,1 МПа है।"),
    "Нарушения топливоподачи перечислены среди причин потери мощности двигателя.": (
        "Халал дар таъминоти сӯзишворӣ яке аз сабабҳои кам шудани иқтидори муҳаррик аст.",
        "Yonilgʻi uzatilishidagi nosozliklar dvigatel quvvati pasayishining sabablari qatorida keltirilgan.",
        "ईंधन आपूर्ति में खराबी को इंजन की शक्ति कम होने के कारणों में गिना गया है।"),
    CHECK_MODEL: (
        "Модел ва навъи муҳаррикро бо шиносномаи мошин муқоиса кунед.",
        "Dvigatel modeli va modifikatsiyasini avtomobil pasporti bilan solishtiring.",
        "इंजन के मॉडल और वेरिएंट का वाहन के तकनीकी दस्तावेज़ से मिलान करें।"),
    SAVE: (
        "Натиҷаҳои санҷишро сабт кунед ва дар дархост барои муайян кардани нуқсон саҳифаи дастурро нишон диҳед.",
        "Tekshiruv natijalarini yozing va nuqsonni aniqlash buyurtmasida qoʻllanma sahifasini koʻrsating.",
        "जाँच के परिणाम दर्ज करें और खराबी की जाँच के अनुरोध में निर्देशिका का पृष्ठ लिखें।"),
    NEED_MANUAL: (
        "Саҳифаи дастури модели муҳаррикро илова карда, таҳлилро такрор кунед.",
        "Shu dvigatel modelining qoʻllanmasidan sahifa qoʻshing va tahlilni takrorlang.",
        "इस इंजन मॉडल की निर्देशिका का पृष्ठ जोड़ें और विश्लेषण दोहराएँ।"),
    MISSING: (
        "Дар дастурҳои дастрас барои ин муҳаррик тасдиқ ёфт нашуд.",
        "Bu dvigatel uchun mavjud qoʻllanmalarda tasdiq topilmadi.",
        "इस इंजन के उपलब्ध मैनुअल में इसकी पुष्टि नहीं मिली।"),
    COLD: (
        "Воридшавӣ: 0,30–0,40 мм. Хориҷшавӣ: 0,40–0,50 мм. Барои танзим муҳаррик бояд сард бошад ё аз хомӯш кардани он на кам аз як соат гузашта бошад.",
        "Kiritish: 0,30–0,40 мм. Chiqarish: 0,40–0,50 мм. Sozlash uchun dvigatel sovuq boʻlishi yoki oʻchirilganiga kamida bir soat boʻlgan boʻlishi kerak.",
        "इनलेट: 0,30–0,40 мм। एग्जॉस्ट: 0,40–0,50 мм। समायोजन के लिए इंजन ठंडा होना चाहिए या उसे बंद किए कम से कम एक घंटा बीत चुका होना चाहिए।"),
    "Проверить затяжку гайки регулировочного винта и зазор в клапанном механизме.": (
        "Маҳкамии гайкаи винти танзимкунанда ва фосилаи механизми клапанҳоро санҷед.",
        "Rostlash vinti gaykasining mahkamligini va klapan mexanizmidagi tirqishni tekshiring.",
        "एडजस्टिंग स्क्रू के नट की कसावट और वाल्व तंत्र के क्लियरेंस की जाँच करें।"),
    "Возможны нарушение регулировки зазора и ослабление гайки регулировочного винта.": (
        "Танзими фосила метавонад вайрон шуда бошад ё гайкаи винти танзимкунанда суст шуда бошад.",
        "Tirqish sozlamasi buzilgan yoki rostlash vintining gaykasi boʻshashgan boʻlishi mumkin.",
        "संभावित कारण क्लियरेंस की गलत सेटिंग और एडजस्टिंग स्क्रू के नट का ढीला होना हैं।"),
    "Большой зазор увеличивает ударную нагрузку и износ деталей ГРМ.": (
        "Фосилаи калон сарбории зарбавӣ ва фарсудашавии қисмҳои механизми тақсимоти газро зиёд мекунад.",
        "Katta tirqish zarb yuklamasini va gaz taqsimlash mexanizmi detallarining yeyilishini oshiradi.",
        "अधिक क्लियरेंस से वाल्व तंत्र के पुर्जों पर आघात भार और घिसाव बढ़ते हैं।"),
    "Контролировать зазоры при первом ТО-2 и далее через одно ТО-2.": (
        "Фосилаҳоро ҳангоми аввалин ТО-2 ва баъд дар ҳар дуюмин ТО-2 санҷед.",
        "Tirqishlarni birinchi ТО-2 da va undan keyin har ikkinchi ТО-2 da tekshiring.",
        "पहली ТО-2 सर्विस में और उसके बाद हर दूसरी ТО-2 सर्विस में क्लियरेंस जाँचें।"),
    "Утечки во впускном или выпускном тракте также могут создавать посторонний шум.": (
        "Ихроҷ аз роҳи воридшавӣ ё хориҷшавӣ низ метавонад садои ғайримуқаррарӣ ба вуҷуд орад.",
        "Kiritish yoki chiqarish yoʻlidagi sizish ham begona shovqinga sabab boʻlishi mumkin.",
        "इनटेक या एग्जॉस्ट मार्ग में रिसाव से भी असामान्य आवाज़ आ सकती है।"),
    "Среди возможных причин вибрации — форсунки, дисбаланс, гаситель колебаний и крепление двигателя.": (
        "Аз сабабҳои эҳтимолии ларзиш форсункаҳо, номувозинатӣ, хомӯшкунандаи ларзиш ва маҳкамкунии муҳаррик мебошанд.",
        "Tebranishga forsunkalar, nomuvozanat, tebranish soʻndirgichi yoki dvigatel mahkamlagichlari sabab boʻlishi mumkin.",
        "कंपन के संभावित कारणों में इंजेक्टर, असंतुलन, वाइब्रेशन डैम्पर और इंजन की माउंटिंग शामिल हैं।"),
    "При подозрении на форсунку выполнить диагностический тест № 10 по руководству.": (
        "Агар ба форсунка шубҳа бошад, мувофиқи дастур санҷиши ташхисии № 10-ро иҷро кунед.",
        "Forsunkadan shubhalansangiz, qoʻllanma boʻyicha № 10 diagnostika sinovini bajaring.",
        "इंजेक्टर में खराबी का संदेह हो तो निर्देशिका के अनुसार डायग्नोस्टिक टेस्ट № 10 करें।"),
    "Для прогретого двигателя при 80–100 °C приведены 400–635 кПа на номинальных оборотах и минимум 100 кПа при 700±50 об/мин. Для длительно эксплуатируемого двигателя нижние границы отдельно указаны как 300 и 60 кПа соответственно.": (
        "Барои муҳаррики гармшуда дар 80–100 °C фишор дар гардиши номиналӣ 400–635 кПа ва дар 700±50 об/мин на кам аз 100 кПа нишон дода шудааст. Барои муҳаррики муддати дароз истифодашуда ҳадҳои поёнӣ мутаносибан 300 ва 60 кПа мебошанд.",
        "80–100 °C gacha qizigan dvigatel uchun nominal aylanishda 400–635 кПа, 700±50 об/мин da esa kamida 100 кПа koʻrsatilgan. Uzoq ishlatilgan dvigatel uchun quyi chegaralar tegishlicha 300 va 60 кПа.",
        "80–100 °C तक गर्म इंजन के लिए नाममात्र गति पर 400–635 кПа और 700±50 об/мин पर कम से कम 100 кПа दिए गए हैं। लंबे समय से चल रहे इंजन के लिए निचली सीमाएँ क्रमशः 300 और 60 кПа हैं।"),
}

PROMPTS = {
    "Какие причины возможны?": ("Сабабҳои эҳтимолӣ кадоманд?", "Qanday sabablar boʻlishi mumkin?", "संभावित कारण क्या हैं?"),
    "Какие проверки провести?": ("Кадом санҷишҳоро гузаронам?", "Qanday tekshiruvlar oʻtkazish kerak?", "कौन सी जाँच करनी चाहिए?"),
    "Чем это опасно?": ("Ин чӣ хатар дорад?", "Bu nimasi bilan xavfli?", "इसमें क्या जोखिम है?"),
    "Какой должен быть зазор?": ("Фосила бояд чӣ қадар бошад?", "Tirqish qancha boʻlishi kerak?", "क्लियरेंस कितना होना चाहिए?"),
}


def checked_language(code):
    if not isinstance(code, str) or code not in LANGUAGES:
        raise ValueError("Доступны языки ru, tg, uz, hi.")
    return code


def normalized_question(question):
    def key(value):
        value = re.sub(r"[?!.,।]+$", "", value.strip().casefold())
        return re.sub(r"['’‘ʻʼ`]", "'", value)

    lookup = key(question)
    for ru, variants in PROMPTS.items():
        if any(key(variant) == lookup for variant in variants):
            return ru
    if re.search(r"загора|загор|горит|срабатыва", question, re.I):
        question = re.sub(r"\bмасл[её]нк(?:а|и|у)\b", "лампа давления масла", question, flags=re.I)
    # Manuals label torque tables «момент затяжки»; mechanics often ask using a verb.
    # Keep the component and engine designation so unrelated fasteners still abstain.
    modal = r"(?:(?:надо|нужно|следует)\s+)?"
    tighten = r"(?:затянуть|затягивать|затягивают)"
    torque = re.match(
        r"^(?:а\s+)?(?:(?:подскажи(?:те)?|скажи(?:те)?)[,\s]+)?"
        rf"(?:(?:(?:с\s+)?каким\s+моментом|до\s+какого\s+момента)\s+{modal}(?:тянуть|{tighten})"
        rf"|(?:с\s+)?каким\s+усилием\s+{modal}{tighten})(?:\s+(.+))?$",
        question.strip().rstrip("?!."), re.I,
    )
    if torque:
        component = re.sub(r"\bшатунные\s+(болты|гайки)\b", lambda m:
                           "шатунных " + ("болтов" if m[1].casefold() == "болты" else "гаек"),
                           torque[1] or "", flags=re.I)
        return ("Какой момент затяжки " + component).rstrip() + "?"
    return question


def _phrase(text, language):
    if language == "ru":
        return text, False
    match = re.fullmatch(r"(.*?)(\s+\[\d+\])?", text.strip())
    if not match or match[1] not in PHRASES:
        return text, False
    translated = PHRASES[match[1]][LANGUAGES.index(language) - 1]
    return translated + (match[2] or ""), True


def _status(flags, language):
    if language == "ru" or not any(flags):
        return "original"
    return "translated" if all(flags) else "partial"


def localize(analysis, language):
    language = checked_language(language)
    pages = analysis["sources"]
    steps = []

    def step(original, source_index=None):
        text, translated = _phrase(original, language)
        valid = source_index is not None and 1 <= source_index <= len(pages)
        steps.append({"text": text, "original": original, "translated": translated,
                      "sources": [pages[source_index - 1]] if valid else [],
                      "source_indices": [source_index] if valid else []})

    outcome = analysis.get("status")
    if outcome in ("check_failed", "model_mismatch", "normal") or (outcome == "anomaly" and analysis.get("ticket_block_reason")):
        for action in analysis["actions"]:
            step(action)
        return {"language": language, "original_language": "ru", "steps": steps,
                "status": _status([s["translated"] for s in steps], language)}
    step(CHECK_MODEL)
    if pages:
        for index, page in enumerate(pages, 1):
            for fact in page.get("facts", []):
                if fact["kind"] == "norm":
                    step(f"{fact['text']} [{index}]", index)
        for original in analysis["actions"]:
            citation = re.search(r"\s*\[(\d+)\]\s*$", original)
            step(original, int(citation[1]) if citation else None)
        step(SAVE)
    else:
        step(NEED_MANUAL)
    return {"language": language, "original_language": "ru", "steps": steps,
            "status": _status([s["translated"] for s in steps], language)}


def localize_answer(answer, language):
    language = checked_language(language)
    original = answer["text"]
    rendered = [_phrase(line, language) for line in original.split("\n\n")]
    status = _status([found for _, found in rendered], language)
    return {**answer, "original_text": original, "language": language,
            "text": "\n\n".join(text for text, _ in rendered),
            "translation": {"language": language, "status": status, "original_text": original}}
