# 体育赛事编排调度服务

赛程主管、裁判组和代表队通过调度服务管理比赛项目、场次编排、成绩录入和排名计算，确保每个赛项的赛程不冲突、成绩可溯源。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 成绩录入与排名

成绩记录的场次归属支持两种客户端写法：

- 新客户端提交正式场次编号（`场次编号` 或数字形式的 `对应场次`）。编号严格按场次定位，只采用该场实际所属赛项和该场已公布的组别，不会按同名赛项改判。
- 旧客户端只填赛项名称。同一赛项存在多个预赛场时，需借助现场参赛登记（`/api/intake/participation`）或场次名单唯一判定；无法唯一判定时记录保留 `原始输入`、`定案状态=无法唯一分配` 和 `归属依据`，但不进入任何组别的排名，也不作为名次交接依据。

`录入成绩` 动作会为成绩记录出具录分确认回执（`回执状态/回执编号/回执赛项/回执组别/回执场次`）。排名端只消费已确认、场次归属唯一且组别已公布的回执，按组别分别计算名次；同一真实完赛经名称与编号两条路径确认时只入榜一次。`POST /api/score_entry/{id}/actions` 的 `更正成绩` 会把记录置为待确认，在更正核定前该组别不能确认排名或交接名次。

`POST /api/award/{id}/actions` 支持 `申请交接` 与 `核发名次`：只要颁奖申请尚未开始核发，赛务可依据该组别的录分处理状态判断能否把有效名次交给奖项设置；一旦核发则冻结名次变更。
