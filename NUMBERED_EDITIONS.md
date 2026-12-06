# 限量版发行与结清

普通版按 README 中的接口和响应办理。每个工坊使用一个发行端和一个配套印台。两端各自使用原账库。发行服务可从 `WORKSHOP_STATION_URL` 取得配套印台的 HTTP 地址。

## 发行与印台交件

- 发行端 `POST /editions` 可在原有 `revision` 和 `offsets` 之外接受正整数 `number_limit`。提供此字段即为限量版，号码从 1 到该值。响应仍提供 `edition` 和 `bundle`。印台仍可用 `POST /receipts` 的 `{"bundle": …}` 请求核收固定件，照常试印和终印。
- 发行端 `POST /number-grants` 接受 `{"edition":"E1","number":2}`。成功为 200，响应含可原样交给印台的 `grant`。同版同号复领原许可。结清受理后，段内从未发过的号不可首次发号。
- 对已核收固定件的版次，印台用 `POST /receipts` 接受 `{"grant": …}`。成功为 200，响应含 `edition` 和 `number`。许可属于其发行版次和配套印台。收许可时不指定纸。已作废号码的迟到许可返回 409。
- 对限量纸，印台 `POST /handover` 接受 `{"request":"H1","sheet":"P","number":1}`。纸须有同版实印，印台须已收妥该版次该号的许可。成功为 200，返回原交件字段及 `number`。同版次的每个号码和每张限量纸各只可首次绑定一次。原号同参可复领成功原单。限量纸无号交件、版次或许可不符、已绑定或作废后尝试首交，均返回 409。普通纸不接受限量编号，普通交件的原响应保持原样。

## 结清申请与查询

发行端 `POST /edition-closes` 接受 `{"request":"CLOSE-A","edition":"E1","through":4}`。`through` 为从 1 起的结清段末号，须在该版次号段内。每版只接受一个申请。已受理的申请同参续办，异参或同版另建申请返回 409。

`GET /edition-closes/{request}` 只读。欠据时，提交或查询均返回 202，正文含 `request`、`edition`、`through` 与 `status:"pending"`，无 `entries`。正式单返回 200，含同样的申请字段、`status:"closed"` 和按号升序排列的 `entries`。条目的格式如下。

```json
[
  {"number":1,"status":"delivered","handover":"HP","impression":"IP"},
  {"number":2,"status":"void"},
  {"number":3,"status":"void"},
  {"number":4,"status":"void"}
]
```

实交条目的 `handover` 与 `impression` 为原交件和原实印请求号。即使原成功响应丢失，先已成立的交件仍须列入。永久作废后，该号的任何迟到许可与首交请求都不能兑现。发行端可据未发号事实核清未发号，全段未发时印台停机也可完成。对已经发出的号码须核到实际交件或永久作废。恢复联络并核齐后，按原申请号续办可领取正式单。已签出的正式单可原样复领。段外可继续发新许可，已实收的段外许可可继续离线交件。

JSON 整数不包含布尔值。无效字段、格式或号码范围返回 400，未知版次、纸号或查询申请号返回 404，业务冲突返回 409。错误响应含 `error` 字段。其他已有接口依 README 办理。

## 请求演练

`python3 -B numbered_fixture.py probe` 创建一格红版和普通纸样，丢弃交件响应正文后重开印台，按原请求核回同一份交件原单。

`python3 -B numbered_fixture.py exercise` 用六号限量版复演结清至 4。1 号已交但失答，2 号许可仍在途，3 号已收妥但未交，4 号从未发出。印台不可达时，申请待核且 4 号不能首次发出，6 号仍能发出。发行端停机时可交出已收妥的 5 号。恢复联络后正式单列 HP/IP 和三个作废号，2 号迟到许可、2 号首交和 3 号首交均被拒绝。另有一版在印台不可达时结清未发号段。

基线清单的 `verify` 跑完整原回归，`demo` 运行普通纸样演练。限量功能交付时可将 `verify` 接到 `python3 -B numbered_fixture.py verify` 同时核验原回归与限量链路，将 `demo` 接到 `python3 -B numbered_fixture.py exercise` 展示逐号结清。两条演练在业务断言失败时返回非零。`numbered_fixture.py serve --host 127.0.0.1 --port 8000` 可预览两端接口，发行路径直接访问，印台路径加 `/station`，如 `/station/handover`。`GET /_ready` 返回就绪状态。可选 `--directory` 指向已有账库目录，以便手工重开后复领。
