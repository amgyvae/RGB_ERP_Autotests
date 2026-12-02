# Развёртывание автотестов RGB ERP и точный запуск в 06:00 Алматы

В этом руководстве описаны оба режима работы:
1. **Без своего сервера (прямо сейчас):** точный ежедневный старт GitHub Actions ровно в **`06:00:00` Алматы** через бесплатный `cron-job.org`.
2. **Свой сервер (`autotest-runner` в Docker):** круглосуточный API для вкладки **`/admin/autotesting`** в портале `testportal.rgbgroup.kz` + встроенный планировщик `06:00:00` Алматы.

---

## Часть 1. Точный старт GitHub Actions ровно в `06:00:00` Алматы (без своего сервера)

Встроенный `schedule` (cron) в GitHub Actions на бесплатных репозиториях может задерживаться на 3–16 часов.
В отличие от него, триггер **`repository_dispatch`** (уже добавлен в `.github/workflows/morning-autotests.yml`) запускает автотесты **мгновенно за 5–10 секунд**.

### Шаг 1. Создайте токен GitHub (PAT)
1. Откройте [GitHub → Settings → Developer settings → Fine-grained tokens](https://github.com/settings/personal-access-tokens/new).
2. Нажмите **Generate new token**:
   - **Token name:** `RGB-ERP-Cron-0600`
   - **Expiration:** 1 year (или Custom)
   - **Repository access:** Only select repositories → выберите `amgyvae/RGB_ERP_Autotests`
   - **Permissions → Repository permissions:**
     - **Contents:** `Read and write` (требуется GitHub API для `repository_dispatch`)
     - **Actions:** `Read and write`
3. Нажмите **Generate token** и скопируйте токен (`github_pat_...`).

### Шаг 2. Настройте расписание на cron-job.org (бесплатно)
1. Зайдите на [https://cron-job.org](https://cron-job.org) (бесплатный аккаунт).
2. Нажмите **Create Cronjob**:
   - **Title:** `RGB ERP Autotests 06:00 Almaty`
   - **URL:** `https://api.github.com/repos/amgyvae/RGB_ERP_Autotests/dispatches`
   - **Execution schedule:** Every day at **06:00**
   - **Timezone:** `Asia/Almaty` (или `Asia/Aqtau` / UTC+5)
3. Откройте вкладку **Advanced**:
   - **Request method:** `POST`
   - **Headers** (добавьте 3 заголовка):
     - `Accept`: `application/vnd.github+json`
     - `Authorization`: `Bearer ВАШ_ТОКЕН_GITHUB`
     - `Content-Type`: `application/json`
   - **Request body:**
     ```json
     {"event_type": "run-autotests"}
     ```
4. Нажмите **Test run** → должен вернуться статус `204 No Content`, а во вкладке GitHub Actions мгновенно появится запуск `Daily ERP Autotests (06:00 Almaty)`.
5. Нажмите **Create**.

Готово! С этого момента тесты будут стартовать **каждый день ровно в `06:00:00` Алматы**, а резервные `schedule`-кроны в GitHub автоматически увидят, что прогон за сегодня уже прошёл, и пропустятся за 5 секунд.

---

## Часть 2. Деплой своего Docker-сервера (`autotest-runner`) для портала

Когда будете готовы запустить модуль **Администрирование → Автотестирование** прямо на `testportal.rgbgroup.kz`:

### Требования к серверу
- Linux (Ubuntu 22.04 / 24.04) с установленными `docker` и `docker compose`
- От **2 vCPU / 4 ГБ RAM** (для Chromium + Java 17 Headless NCALayer)

### Вариант А: На корпоративном тестовом сервере (рядом с контейнером `front`)
1. Склонируйте репозиторий `RGB_ERP_Autotests` на сервер (например, в `/opt/rgb-autotests`):
   ```bash
   git clone https://github.com/amgyvae/RGB_ERP_Autotests.git /opt/rgb-autotests
   cd /opt/rgb-autotests
   ```
2. Скопируйте на сервер секретные файлы (не хранятся в Git):
   - `.env` (логины, пароли, `TG_TOKEN`, `TG_CHATS`, `GOOGLE_SPREADSHEET_ID`)
   - `service_account.json` (ключ Google Таблицы)
   - папку `certs/` (ключи ЭЦП `.p12`)
3. Убедитесь, что Docker-сеть `rgb-network` существует (она уже используется в `front-prod/docker-compose.yml`):
   ```bash
   docker network ls | grep rgb-network || docker network create rgb-network
   ```
4. Запустите контейнер `autotest-runner`:
   ```bash
   docker compose -f docker-compose.autotest.yml up -d --build
   ```
5. Проверьте, что сервер отвечает:
   ```bash
   curl http://127.0.0.1:8095/api/autotest/health
   ```
6. В `front-prod/nginx.conf` уже прописан безопасный прокси `location ^~ /api/autotest/` на `http://autotest-runner:8095`. После выкатки обновлённого фронта в ветку `test` раздел `https://testportal.rgbgroup.kz/admin/autotesting` сразу начнёт работать с реальным сервером.

### Вариант Б: На отдельном VPS
1. Если на VPS нет сети `rgb-network`, создайте её командой `docker network create rgb-network` и запустите `docker compose -f docker-compose.autotest.yml up -d --build`.
2. На тестовом сервере в `front-prod/nginx.conf` замените `http://autotest-runner:8095` на `http://<IP_ВАШЕГО_VPS>:8095` (и ограничьте доступ к порту `8095` через `ufw` только с IP вашего тестового сервера).
