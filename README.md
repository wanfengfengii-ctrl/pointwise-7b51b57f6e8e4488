# 柳桥社区电台合录服务

导播登记三人的麦克风并确认试音。录音员按原拍交入样点，制作员签出节目和返听件。助播在独立服务上补收片段，录音端下线后仍可抽听。交班员凭成片号将节目和录制出处交给下一班。

## 运行

使用 Python 3.11 标准库。在项目根目录运行完整回归和样例。

```sh
python3 -B check_project.py
python3 -B -m session.sample_run
```

样例默认使用临时数据库。需要重复核对持久样例时，在项目目录给出两个不同的数据库文件。

```sh
python3 -B -m session.sample_run --source-db sample-source.sqlite --monitor-db sample-monitor.sqlite
```

样例按固定场次和业务键复用原号，补办缺项。样例键被不同的人工录音占用时保留原值，输出 `skipped` 和冲突位置。可分别常驻运行两个服务。

```sh
python3 -B -m production.console --db source.sqlite --port 8100 [--relay-policy dispatch|prepared]
python3 -B -m monitor.console --db monitor.sqlite --port 8101
```

`--relay-policy` 缺省为 `dispatch`（首份交接件签出即交权），`prepared` 表示先获返听站备妥确认再签出可办件。

两个端口均只绑定 `127.0.0.1`。省略端口或指定 0 可自动分配端口。服务启动后输出实际访问地址。请求和响应均使用 JSON，GET 参数放在查询串中。

## 源端 API

| 方法及路径 | 参数与正常响应 |
| --- | --- |
| POST `/soundcheck` | `session_id`、`configuration_key`、`seats`、`listeners`、`microphones`、`samples`。席位写作 `{"seat_id":"desk","people":["A","B"]}`，话筒写作 `{"microphone_id":"ia","owner":"A","use":"interruption"}`。用途也可为 `explanation`。每支麦的 `samples` 为该麦编号到试音整数数组的映射。响应含逐麦 `reports` 和通过后的 `configuration_id`。 |
| POST `/start` | `configuration_id`、本场 `recording_key`、可选 `first_beat`（默认 1）、可选布尔 `mic_relay`（缺省 `false`，随首次开录固定）。响应含所确认的 `configuration`、`recording_id` 和独立的冻结录制身份 `take_id`。 |
| POST `/record` | `recording_id`、`beat`、`microphone_id`，以及 `sample` 整数或 `silence:true`。返回已登记的 `entry` 和连续收音 `watermark`。 |
| GET `/record` | 查询参数 `recording_id`、`beat`、`microphone_id`。读取首笔原记录，位置未登记时返回 `missing`。 |
| POST `/issue` | `recording_id`、`start_beat`、`end_beat`、`kind`（`monitor`、`relay_monitor` 或 `program`）。齐备时返回 `package`，其中包含 `package_id`、`segment_id`、冻结录制身份、原拍窗和正文。将完整返听封件原样传给返听端。`relay_monitor` 仅用于已登记交麦单的试用录制，正文外另带 `relay_id`、`microphone_id`、`old_owner`、`new_owner` 和 `candidate_beats`。 |
| GET `/take` | 查询参数 `segment_id`。按冻片号读取拍窗、原始条目、配置和录制出处。 |
| POST `/finish` | `package_id`。核对所选节目是否覆盖该录制的全部必交拍。齐备时返回 `release` 和签存成片号。 |
| GET `/finish` | 查询参数 `release_id`。按原号读取已签存的 `release` 快照。 |
| POST `/mic-relay` | 交麦单办理入口。请求带 `action`、`relay_id`、本端 `request_id` 及动作参数；棚端支持 `register`、`prepare`、`dispatch`、`decide`、`reconcile`，字段口径见 `MIC_RELAY.md`。成功响应带 `status: "ok"`，欠据待核返回 202。 |
| GET `/mic-relay` | 查询参数 `relay_id`。返回本端进度 `relay_id`、`can_decide`，已核定时另带 `decision`。 |
| GET `/mic-relay/policy` | 棚端返回公布口径 `{"policy": "dispatch"}` 或 `{"policy": "prepared"}`。 |

## 返听端 API

| 方法及路径 | 参数与正常响应 |
| --- | --- |
| POST `/receive` | `package` 为源端签出的完整返听封件（含 `relay_monitor` 专用件）。返回 `receipt_id`、`package_id`、`start_beat` 和 `end_beat`。 |
| POST `/listen` | `session_id`、`take_id`、`listener`、`start_beat`、`end_beat`。齐备时返回 `beats`、`samples` 和各拍实际 `sources`；交麦试用录制齐备时另带 `decision`，欠裁决或欠任一拍专用实收时返回 202 `waiting`。 |
| POST `/mic-relay` | 返听站交麦办理入口，支持 `accept`、`decide`、`reconcile`。 |
| GET `/mic-relay` | 查询参数 `relay_id`。返回站端进度 `relay_id`、`can_decide`，已核定时另带 `decision`。 |

合法业务提交返回 HTTP 200。交麦办理欠据待核（如备妥口径下未到站端备妥确认的 `dispatch`、试用录制欠裁决或欠专用实收的 `/listen`）返回 HTTP 202，载荷仍为 `status: "waiting"`。`waiting` 表示所需原拍或实收件不足，`not_ready` 表示配置未通过试音，`pending_finish` 表示节目欠拍。等待结果没有部分音频或新成片号。无效参数、已知录制的未知监听者和不支持的封件用途返回 HTTP 400，按号查询未知资源返回 HTTP 404，异值重投、相同业务键的异内容和同件号异内容返回 HTTP 409。配置、开录、收音、出件、实收及签存的同值重投沿用原号。

## 拍窗和计算

拍窗是含首尾的正整数原拍。数值零和明确静音的计算幅度同为零，各自的登记类型仍可查。缺测以没有条目表示。试音峰值取样点绝对值最大值，超过 10 给削峰提示。全席节目使用冻结配置中的所有话筒。个人返听先去掉本人所有话筒，再按同样的口径计算。只要剩下任一路插话在当前拍或上一原拍的绝对幅度至少为 6，就把当前讲解和减半并向零取整。加上当前插话和后截到 [−10,10]。首录拍之前视为静音，其他拍窗从真实的上一原拍取前情。前情仅供计算。幅度和计算均为整数。

两个服务各用一份 SQLite 库。不同冻片仍可属于同一冻结录制，同源重叠拍优先选最先实收的可用件。其他录制的同号拍不会补入。`finish` 在源库内从首录拍核对到本次确认时已登记的最高原拍，含明确静音及其中的空档。历史成片按签存值读取。样例的三拍节目为 `[10,4,10]`，A 的返听为 `[8,8,8]`，C 的返听为 `[6,0,8]`。这些数组分别由样例的实际签存和离线领取产生。
