# 卷内原作揭晓

## 请求与回件

出卷台 `POST /packets` 在原请求上接受可选 `reviewer`，取值沿用讲评请求的非空评委名称。带该字段的卷为该评委开启一次揭晓。补发仍由 `GET /packets/{packet_id}` 返回同一发行件。现场仍用 `POST /receive` 实收，卷未实收时揭晓暂候。匿名卷和实收查询继续隐藏原作正文、内部展样号及私人底稿的实际对应。

向出卷台 `POST /reveals` 提交三个字段 `reveal_id`、`packet_id` 和 `source`。三项均使用现有编号格式。`source` 是原作编号，须至少在原卷的一个合法解释中占一个来源位置。该请求为发卷时指定的评委办理。课堂沿用可信工作间的调用约定，原目录由工作人员使用，评委经揭晓入口领原作。

```json
{"reveal_id":"show-1","packet_id":"roll-known","source":"P"}
```

已成立的揭晓返回 HTTP 200。示例使用原目录中的 P。

```json
{"reveal_id":"show-1","original_id":"P","label":"槐树下的印样","content":"same-print-content"}
```

评委一旦持久获得按该号领取资料的权利，揭晓即成立，收到回包的时刻可以更晚。卷尚未实收或本次放行未明时返回 HTTP 202，回件无原作正文。有效揭晓进入办理后保留原号与参数，同参可续办或重开后复领同一成功回件。已绑定的号改参、另一号争用已在办理或已经揭晓的卷、卷未启用及原作未出现在原卷解释中，均返回 HTTP 409。未知卷或原作返回 HTTP 404。字段缺失、多余或取值无效返回 HTTP 400。

现场 `POST /reviews` 延续原请求格式。原有待定、受理、拒绝及首执复领口径继续适用。揭晓先成立时，把原作加入指定评委在该卷的已辨认集合，按最新共同解释裁决。盲评首执先成立时按原号复领，后来发生的揭晓不改该回件。断联时，普通讲评、其他评委和裁决仍可确定的盲评继续办理。只有在途揭晓是否成立会改变这次裁决时可返回 HTTP 202，此时无首执或终态，同参可继续。它与全卷解释本身产生的 `pending` 相区分。两台可达且依据齐备时办理到确定结果，旧卷和已签发固定册沿原接口读取。

## 请求样例

可用 `demo.py` 的 `prepare_catalog` 准备 P、Q、展样 `p-one` 与 `q-one` 及线索。将原 `matinee` 辨认快照安装到现场，快照中没有名为 `Lin` 的评委记录。

向出卷台 `POST /packets` 提交以下请求，用回应中的 `packet` 字符串经现场 `POST /receive` 实收。

```json
{"packet_id":"roll-known","round_id":"evening","previous_round_id":"matinee","samples":[{"alias":"X","sample_id":"p-one"},{"alias":"Y","sample_id":"q-one"}],"sources":["P","Q"],"disclosures":["known-p","known-q"],"reviewer":"Lin"}
```

用上面的 `show-1` 请求揭晓 P 后，向现场提交以下盲评，得到 `rejected` 和空首执。改用新请求号选 Y，会得到 `accepted` 和正式首执。同样输入在另一卷反序办理时，揭晓前先为 X 签发的首执可以原样复领，揭晓后用新号首评 X 会被拒绝。

```json
{"request_id":"blind-x","received_id":"received-roll-known","reviewer":"Lin","aliases":["X"],"mode":"blind","comment":"比较画面边缘的取舍。"}
```

用新卷将 `disclosures` 改为 `["pair"]`，原解释为 PQ 与 QP。揭晓 P 后单评 X 为 `pending`。对该卷用原补证入口提交 `{"members":["X"],"source":"Q","minimum":1,"maximum":1}`，原参重投 X 会得到正式首执。

## HTTP 演练夹具

原服务启动及旧接口见 `README.md`。`reveal_fixture.py` 可在环回地址代理一个 HTTP 服务，做演练时把相应请求发向代理的端口。`HttpRelay(target_port)` 可作为上下文使用，代理端口为 `relay.server.server_port`。`arm("before", method=..., path=...)` 暂停下一次匹配请求的投递。`arm("after", ...)` 在读完上游回应后暂停并丢弃回包。省略方法和路径会匹配下一次请求。使用 `cut.reached.wait(timeout)` 等待到达指定时机，用 `cut.release.set()` 结束暂停。`relay.offline.set()` 暂断代理链路，`clear()` 恢复。代理目标服务重开换用新端口时可更新 `relay.target_port`。

`python3 -B reveal_fixture.py` 用既有原作登记检查演练设施，包括送达前暂停、写入后丢回包、断路及原库回读。
