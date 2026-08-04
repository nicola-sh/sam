# loggrep — выборочный grep логов + SCP

Отдельный CLI (не часть SAM): отбор строк по **времени**, **терминалу** (начало строки) и/или **trace id**, затем опциональная отправка результата на другой сервер по SCP.

## Зачем

Типичные сценарии:

| Задача | Что задать в конфиге |
|--------|----------------------|
| Все строки за последний час | `time.last: 1h` |
| Конкретный trace | `filters.trace_id` |
| Терминал (ATM / TID) | `filters.terminal` |
| Много терминалов, у каждого свой период | `terminals[]` или `terminals_file` (до 50) |
| **Remote: микросервис + день с серверов** | `--service NAME --date YYYY-MM-DD` |
| Полный лог за день (все узлы) | `--service ... --date ... --full` |
| Комбинация | любое AND-сочетание полей |

Лог-файлов может быть много; даты в **именах** и **внутри** строк бывают в разных форматах — скрипт сначала сужает список файлов по имени, потом стримит содержимое.

## Быстрый старт

```bash
cp loggrep/config.example.yaml loggrep/config.yaml
# отредактировать пути, окно времени, фильтры, scp

python -m loggrep -c loggrep/config.yaml
```

Только dry-run (какие файлы попадут в скан, без фильтрации):

```bash
python -m loggrep -c loggrep/config.yaml --discover-only
```

Переопределения с CLI (поверх YAML):

```bash
python -m loggrep -c loggrep/config.yaml --last 2h --trace abc123 --terminal 41123456
python -m loggrep -c loggrep/config.yaml --from "2026-08-04 10:00" --to "2026-08-04 11:00"
```

### Много терминалов (до 50), у каждого своё окно

```yaml
# loggrep/config.yaml
terminals_file: loggrep/terminals.yaml   # или terminals: [...] прямо здесь

output:
  mode: per_terminal                     # {terminal}.txt в output.dir
  dir: ~/logs/loggrep_terminals
```

```yaml
# loggrep/terminals.yaml
terminals:
  - terminal: "41111111"
    from: "2026-06-01"
    to: "2026-06-30"
  - terminal: "42222222"
    from: "2026-07-01"
    to: "2026-07-31"
```

Файлы на диске сканируются **один раз** (union всех окон), строки раскладываются по терминалам с учётом индивидуального `from`/`to`.

### Remote: микросервис + день (несколько серверов)

Вы как посредник: указываете **микросервис** и **день** — loggrep качает логи со всех узлов кластера (или одного сервера), при необходимости grep'ит и отправляет по SCP.

```bash
cp loggrep/config.remote.example.yaml loggrep/config.yaml
cp loggrep/infrastructure.example.yaml loggrep/infrastructure.yaml
# заполнить host/username/key и пути microservices

python -m loggrep --list-services
python -m loggrep --list-hosts switch-service

# полный лог за день со всех узлов
python -m loggrep --service switch-service --date 2026-08-04 --full

# grep по trace + уточнение по терминалу (local post-filter)
python -m loggrep --service switch-service --date 2026-08-04 --trace abc123 --terminal 41111111

# только часть узлов
python -m loggrep --service switch-service --date 2026-08-04 --hosts fo-01,fo-02 --full
```

Результат на диске:

```
~/logs/loggrep_downloads/switch-service/2026-08-04/fo-01/main_full.txt
~/logs/loggrep_downloads/switch-service/2026-08-04/fo-02/main_full.txt
```

В `infrastructure.yaml` для каждого микросервиса — `service_dir`, `outputs`, `target_type` (cluster/server) и пути к архивам (как в SAM).

## Как это устроено

```
1. Разобрать окно времени (absolute / last Nh|Nm|Nd)
2. Найти файлы по glob'ам; из имени вытащить дату/час
3. Отбросить файлы, которые точно вне окна
4. Стримить .log / .gz: timestamp + sticky-ts + фильтры
5. Записать результат локально
6. (опционально) scp на remote
```

### Даты в имени файла

Поддерживаются типовые шаблоны (и свои через `discovery.filename_date_patterns`):

- `service.2026-08-04.log` / `service.2026-08-04_01.gz`
- `service.20260804.log`
- `service.2026-08-04-14.*.gz` (почасовой архив)
- `.../2026/08/04/...`

Файлы без распознанной даты в имени **не отбрасываются** (могут быть «текущим» `app.log`).

### Даты внутри строк

Несколько форматов подряд (первый матч побеждает):

- `2026-08-04 10:15:30` / `2026-08-04T10:15:30`
- `04.08.2026 10:15:30`
- `2026.08.04 10:15:30`
- `04/08/2026 10:15:30`
- ISO с миллисекундами / запятой

Строки без метки времени наследуют **последний** распознанный timestamp в файле (continuation / stack / multi-line). Если timestamp ещё не встречался — строка попадает в выборку только при текстовом фильтре (trace/terminal), иначе при time-only режиме пропускается.

### Терминал

По умолчанию: строка **начинается** с значения (после опциональных пробелов).  
Режим `filters.terminal_mode: field` — первое поле до пробела/таба/`;`/`,`/`|`.

### Trace id

Подстрока в любой позиции строки (`filters.trace_id`).  
Несколько значений — OR (`filters.trace_ids`).

### Логика фильтров

Все заданные условия объединяются через **AND**:

- время задано → строка должна попадать в окно (по sticky-ts)
- terminal задан → prefix/field match
- trace задан → substring match

## Конфиг

См. [`config.example.yaml`](config.example.yaml). Минимальный пример:

```yaml
sources:
  - glob: "/srv_mproc/mproc/services/*/log/*.log"
  - glob: "/srv_mproc/mproc/services/*/log_arch/*.gz"

time:
  last: 1h          # или from/to

filters:
  # terminal: "41123456"
  # trace_id: "7a1b2c3d"

output:
  path: "~/logs/loggrep_out.txt"

scp:
  enabled: false
  # host: user@other-host
  # remote_dir: /home/user/incoming
```

## SCP

Если `scp.enabled: true`, после записи результата:

```bash
scp <output> <host>:<remote_dir>/
```

Нужен уже настроенный SSH (ключ/agent). Параметры: `scp.host`, `scp.remote_dir`, опционально `scp.extra_args`.

## Тесты

```bash
python -m pytest tests/test_loggrep_*.py -q
```

## Границы

- Это **не** замена SAM (нет vault/UI/кластеров) и **не** `rrn_trace_id.sh` (нет фаз RRN→пары trace).
- Для «весь сегмент от trace до следующей даты» используйте `scripts/rrn_trace_id.sh` или расширьте `filters.segment: until_next_date` (если понадобится — отдельная задача).
