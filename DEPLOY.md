# Развёртывание «Цифрового механика»

Публичный сервер принимает запросы браузера. При использовании внешней модели Python-сервис обращается к её API с серверным ключом. Для веб-сервера достаточно CPU. Команды ниже рассчитаны на Linux с Docker Engine и плагином Docker Compose v2. Выполняйте их из каталога репозитория.

## Запуск на VPS

Подготовьте каталог для данных. Процесс в контейнере работает с UID и GID 10001.

```sh
sudo install -d -m 0750 -o 10001 -g 10001 ./data
docker compose up --build -d --wait
curl -fsS http://127.0.0.1:8080/api/health
```

По умолчанию приложение слушает на VPS по адресу `127.0.0.1:8080`. Для проверки с вашего компьютера можно пробросить порт через SSH, подставив свой адрес, пользователя и порт VPS.

```sh
ssh -NT -o ExitOnForwardFailure=yes -L 18080:127.0.0.1:8080 -p "$SSH_PORT" "$SSH_USER@$SSH_HOST"
```

Пока сеанс открыт, адрес на компьютере — `http://127.0.0.1:18080/`. Для доступа жюри опубликуйте приложение одним из способов ниже.

## Ссылка по IP

Для HTTP на публичном IPv4 VPS с доступным входящим портом 80 добавьте в файл `.env` рядом с `compose.yaml` следующие две строки.

```dotenv
BIND_ADDR=0.0.0.0
WEB_PORT=80
```

Примените настройки командой `docker compose up -d --wait`. Разрешите входящий TCP/80 в панели хостинга и сетевом экране сервера. С другого подключения откройте `http://<публичный-IPv4>/` и выполните реальный запрос через интерфейс. Для использования HTTP выбирайте открытые демонстрационные материалы.

## HTTPS на домене

Направьте A-запись домена на публичный IPv4 VPS. Если есть AAAA-запись, проверьте доступность того же сервера по IPv6. Оставьте в Compose стандартную привязку `127.0.0.1:8080`. При переключении с HTTP по IP удалите из `.env` строки `BIND_ADDR` и `WEB_PORT`, затем выполните `docker compose up -d --wait`. На сервере с установленным Caddy добавьте этот блок в его конфигурацию, заменив имя своим.

```caddyfile
mechanic.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

Откройте TCP/80 и TCP/443. Добавьте в `.env` строку `COOKIE_SECURE=1`, чтобы браузер отправлял cookie сессии по HTTPS. Примените конфигурацию и проверьте ответ извне.

```sh
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
docker compose up -d --wait
curl -fsS "https://$DEMO_DOMAIN/api/health"
```

Переменная `DEMO_DOMAIN` в последней команде должна содержать ваше доменное имя.

## Подключение модели

Для сервера модели с OpenAI-совместимым API можно задать в `.env` её базовый URL, идентификатор и ключ. Используйте сетевой адрес, доступный из контейнера, и защищённое соединение. Пример значений:

```dotenv
MODEL_BASE_URL=https://model.example.org/v1
MODEL_ID=model-name-from-provider
MODEL_API_KEY=replace-with-real-key
```

Ограничьте доступ к файлу и обновите контейнер:

```sh
chmod 600 .env
docker compose up -d --wait
```

Ключ хранится на VPS. Внутри контейнера `localhost` указывает на сам контейнер. SSH с `-L 8080:localhost:8080`, запущенный на ноутбуке, открывает сервис Vast только на ноутбуке. Прямой адрес Vast и адрес вида `ssh3.vast.ai` могут вести на один GPU-инстанс. Сверьте ID в панели Vast и используйте один доступный маршрут для администрирования.

### GPU на Vast через SSH

Если у GPU есть только SSH-вход, туннель можно держать на VPS. Сначала запустите Compose. На VPS задайте `VAST_HOST` и `VAST_SSH_PORT` из панели Vast. В `MODEL_PORT` укажите порт уже работающего API внутри GPU-машины. Например, при запуске vLLM с `--port 8000` укажите 8000.

```sh
GATEWAY=$(docker network inspect digital-mechanic_default --format '{{(index .IPAM.Config 0).Gateway}}')
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
  -L "${GATEWAY}:19001:127.0.0.1:${MODEL_PORT}" \
  -p "$VAST_SSH_PORT" "root@$VAST_HOST"
```

SSH слушает порт 19001 только на адресе Docker-моста. Оставьте сеанс открытым. Во втором терминале на VPS посмотрите адрес для приложения:

```sh
docker network inspect digital-mechanic_default --format 'http://{{(index .IPAM.Config 0).Gateway}}:19001/v1'
```

Запишите этот вывод в `MODEL_BASE_URL` в файле `.env`, укажите `MODEL_ID` и при необходимости `MODEL_API_KEY`. Повторите `docker compose up -d --wait`. Если API поддерживает список моделей, следующая команда проверит доступ непосредственно из контейнера и напечатает их идентификаторы. Ключ в вывод не попадёт.

```sh
docker compose exec -T web python - <<'PYTHON'
import json
import os
import urllib.request

url = os.environ["MODEL_BASE_URL"].rstrip("/") + "/models"
key = os.environ.get("MODEL_API_KEY")
headers = {"Authorization": f"Bearer {key}"} if key else {}
request = urllib.request.Request(url, headers=headers)
with urllib.request.urlopen(request, timeout=10) as response:
    print([entry["id"] for entry in json.load(response)["data"]])
PYTHON
```

На период проверки запустите туннель как службу с перезапуском после обрыва и проверьте её после перезагрузки VPS. Если сеть Compose удалялась, повторно проверьте адрес моста.

## Telegram

Для подключения бота добавьте `TELEGRAM_BOT_TOKEN` в закрытый файл `.env`. После первой сборки веб-сервиса запустите профиль бота тем же Compose-проектом:

```sh
docker compose --profile telegram up -d
docker compose logs --tail=80 telegram
```

Бот использует общую с веб-сервисом базу в `./data`. Токен передаётся только процессу бота. Функции бота и тестовый сценарий описаны в [TELEGRAM.md](TELEGRAM.md).

## Импорт материалов с Яндекс Диска

На машине с Python 3.11+ и сетевым доступом задайте переменную `SHARED_FOLDER_URL` со ссылкой организаторов и выполните:

```sh
python3 tools/import_yandex.py "$SHARED_FOLDER_URL"
```

Скрипт сохраняет иерархию папки в `inputs/`. При повторном запуске уже проверенные файлы пропускаются. Неоконченные загрузки можно повторить той же командой. Каталог материалов исключён из Git и из образа приложения.

Для подключения страниц руководства используйте `python3 tools/import_manual.py --help`. Импортёр требует утилиту `pdftotext` на машине подготовки. Укажите марку двигателя, название источника, диапазон листов и разницу между номером печатной страницы и номером листа PDF. Сохраните полученный JSON как `./data/manuals.json` на VPS с правами на чтение для UID 10001. Затем добавьте в `.env` строку `MANUALS_FILE=/app/data/manuals.json` и выполните `docker compose up -d --wait`. Для активного бота используйте `docker compose --profile telegram up -d --wait`.

## Проверка и восстановление

```sh
docker compose ps
docker compose logs --tail=100 web
docker compose restart web
docker compose up -d --wait
```

Откройте выданную жюри ссылку с телефона через мобильную сеть и пройдите один сценарий целиком. Проверка `/api/health` подтверждает доступность HTTP-процесса. Запрос в интерфейсе дополнительно проверяет прикладной сценарий.

Содержимое каталога `./data` сохраняется при пересоздании контейнера. Для резервной копии файлов, которые сервис может обновлять одновременно, остановите сервис на время копирования, затем снова запустите его. Для повторного показа понадобятся версия кода со сдачи, сохранённые данные и настройки модели.
