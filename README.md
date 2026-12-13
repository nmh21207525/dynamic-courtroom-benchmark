# Dynamic Courtroom Benchmark

供论文合作者在私有仓库审阅庭审环境和评分代码。共 27 案、30 个版本条目。点击下表的 **庭审** 或 **评分** 即可打开源码。每案目录下的 manifest.json 列出配套题包文件名、SHA-256、源码摘要和历史缺件。[下载逐案索引](27案代码索引.csv)。

## 阅读顺序

1. 从下表打开对应版本。先看庭审入口，再看同目录的控制器、工具参数校验和反馈处理。早期四案的最终评分代码在 support 目录。
2. 复盘 041 时分别比较 old-seed、old-gpt 和 revised。042 按两位律师采用的版本分开。版本数不等于独立案件数。
3. 核查实际行动、可见证据、评分理由时，请使用合作者单独获准访问的对应题包。匹配题包摘要后再对照事件编号。代码本身不能证明某条轨迹实际发生过。

## 本地核对

使用 Python 3.11 或更高版本，在仓库根目录运行。以下命令无需案材、网络或密钥。

~~~sh
python3 review.py list
python3 review.py verify
~~~

list 显示原归档的版本与源码完整性，verify 逐个比对本仓库源码与索引中的 SHA-256。两者都不会启动庭审。要核对包括索引和入口在内的交付文件，可在 Mac 执行 shasum -a 256 -c SHA256SUMS。

## 使用外部题包

仅在已获授权且具备匹配题包时使用。将题包保存在仓库外，替换下方目录，输出目录每次选一个新名字。在隔离的离线环境中运行。示例命令沿用原离线入口。

~~~sh
TOPICS="$HOME/court-review-packages"
python3 review.py prepare --case 041 --variant revised --packages "$TOPICS" --out "$PWD/work/041-check"
python3 review.py offline --case 015 --packages "$TOPICS" --out "$PWD/work/015-test"
~~~

prepare 只还原本地工作目录。offline 按原实现运行模拟或回放，不生成真实成绩。不同运行器的离线覆盖范围不同，不能将通过静态核验当作完整双评分验收。不要运行各案旧的部署、远端恢复或正式计费脚本。工作目录含有私有材料，不得提交。

## 版本和共享边界

- 这是私有代码审阅副本。保留各版本的 Python、Shell、启动文件和 requirements.txt。未打包独立案卷、历史请求响应、结果与部署配置。源码中可能含有案名、角色、样例、证据标识及判分逻辑，请勿直接公开或用作盲测律师的输入。
- 仓库中替换了历史本机目录和内部 SSH 地址。manifest.json 的 display_only 标识脱敏副本。其余源码按原摘要核对。review.py 调整了文件读取方式，非代码运行资源及脱敏文件的冻结原件只从与原清单匹配的外部题包读取，并逐项校验摘要。不会用脱敏副本覆盖正式运行文件。
- 原档中 25 案标记源码完整。034、036 各缺 runtime_overlay/native.py 和 runtime_overlay/transport.py，仅供审阅，禁止将其报告为可独立复跑。这里的完整性指历史归档情况。
- 本仓库整理时只验证代码清单、文件摘要与读取流程。未用 27 份真实题包做全量验收，未调用收费模型，未修改原成绩。

## 逐案源码

| 案号 | 版本 | 庭审入口 | 评分入口 | 原档备注 |
| --- | --- | --- | --- | --- |
| 003 | [adopted](cases/003/adopted/manifest.json) | [庭审](cases/003/adopted/runtime/cases/003_Moore/engine/run.py) | [评分](cases/003/adopted/support/CA-PILOT-003/03_%E8%AF%84%E5%88%86%E5%B7%A5%E7%A8%8B/mixed_scoring/worker.py) | — |
| 004 | [adopted](cases/004/adopted/manifest.json) | [庭审](cases/004/adopted/runtime/cases/004_Munoz/engine/run.py) | [评分](cases/004/adopted/support/CA-PILOT-004/03_%E8%AF%84%E5%88%86%E5%B7%A5%E7%A8%8B/mixed_scoring/worker.py) | — |
| 005 | [adopted](cases/005/adopted/manifest.json) | [庭审](cases/005/adopted/runtime/engine/run.py) | [评分](cases/005/adopted/support/CA-PILOT-005/03_%E8%AF%84%E5%88%86%E5%B7%A5%E7%A8%8B/mixed_scoring/worker.py) | — |
| 006 | [adopted](cases/006/adopted/manifest.json) | [庭审](cases/006/adopted/runtime/engine/run.py) | [评分](cases/006/adopted/support/CA-PILOT-006/03_%E8%AF%84%E5%88%86%E5%B7%A5%E7%A8%8B/mixed_scoring/worker.py) | — |
| 015 | [adopted](cases/015/adopted/manifest.json) | [庭审](cases/015/adopted/runtime/benchmark/engine/run.py) | [评分](cases/015/adopted/runtime/benchmark/scoring/formal.py) | — |
| 016 | [adopted](cases/016/adopted/manifest.json) | [庭审](cases/016/adopted/runtime/benchmark/engine/run.py) | [评分](cases/016/adopted/runtime/benchmark/scoring/formal.py) | — |
| 021 | [adopted](cases/021/adopted/manifest.json) | [庭审](cases/021/adopted/runtime/engine/run.py) | [评分](cases/021/adopted/runtime/scoring/grade.py) | — |
| 023 | [adopted](cases/023/adopted/manifest.json) | [庭审](cases/023/adopted/runtime/engine/run.py) | [评分](cases/023/adopted/runtime/scoring/grade.py) | — |
| 025 | [adopted](cases/025/adopted/manifest.json) | [庭审](cases/025/adopted/runtime/engine/run.py) | [评分](cases/025/adopted/runtime/scoring/mixed_four.py) | — |
| 027 | [adopted](cases/027/adopted/manifest.json) | [庭审](cases/027/adopted/runtime/engine/run.py) | [评分](cases/027/adopted/runtime/scoring/grade.py) | — |
| 028 | [adopted](cases/028/adopted/manifest.json) | [庭审](cases/028/adopted/runtime/engine/run.py) | [评分](cases/028/adopted/runtime/scoring/grade.py) | — |
| 029 | [adopted](cases/029/adopted/manifest.json) | [庭审](cases/029/adopted/runtime/engine/run.py) | [评分](cases/029/adopted/runtime/scoring/formal.py) | — |
| 033 | [adopted](cases/033/adopted/manifest.json) | [庭审](cases/033/adopted/runtime/engine/run.py) | [评分](cases/033/adopted/runtime/scoring/grade.py) | — |
| 034 | [adopted](cases/034/adopted/manifest.json) | [庭审](cases/034/adopted/runtime/engine/run.py) | [评分](cases/034/adopted/runtime/scoring/grade.py) | 缺两份运行文件 |
| 036 | [adopted](cases/036/adopted/manifest.json) | [庭审](cases/036/adopted/runtime/engine/run.py) | [评分](cases/036/adopted/runtime/scoring/grade.py) | 缺两份运行文件 |
| 038 | [adopted](cases/038/adopted/manifest.json) | [庭审](cases/038/adopted/runtime/benchmark/engine/run.py) | [评分](cases/038/adopted/runtime/benchmark/scoring/formal.py) | — |
| 041 | [old-seed](cases/041/old-seed/manifest.json) | [庭审](cases/041/old-seed/runtime/benchmark/engine/run.py) | [评分](cases/041/old-seed/runtime/benchmark/scoring/formal.py) | — |
| 041 | [old-gpt](cases/041/old-gpt/manifest.json) | [庭审](cases/041/old-gpt/runtime/benchmark/engine/run.py) | [评分](cases/041/old-gpt/runtime/benchmark/scoring/formal.py) | — |
| 041 | [revised](cases/041/revised/manifest.json) | [庭审](cases/041/revised/runtime/benchmark/engine/run.py) | [评分](cases/041/revised/runtime/benchmark/scoring/formal.py) | — |
| 042 | [adopted-gpt](cases/042/adopted-gpt/manifest.json) | [庭审](cases/042/adopted-gpt/runtime/benchmark/engine/run.py) | [评分](cases/042/adopted-gpt/runtime/benchmark/scoring/formal.py) | — |
| 042 | [adopted-seed](cases/042/adopted-seed/manifest.json) | [庭审](cases/042/adopted-seed/runtime/benchmark/engine/run.py) | [评分](cases/042/adopted-seed/runtime/benchmark/scoring/formal.py) | — |
| 050 | [adopted](cases/050/adopted/manifest.json) | [庭审](cases/050/adopted/runtime/engine/run.py) | [评分](cases/050/adopted/runtime/scoring/formal.py) | — |
| 051 | [adopted](cases/051/adopted/manifest.json) | [庭审](cases/051/adopted/runtime/engine/run.py) | [评分](cases/051/adopted/runtime/scoring/formal.py) | — |
| 054 | [adopted](cases/054/adopted/manifest.json) | [庭审](cases/054/adopted/runtime/engine/run.py) | [评分](cases/054/adopted/runtime/scoring/formal.py) | — |
| 056 | [adopted](cases/056/adopted/manifest.json) | [庭审](cases/056/adopted/runtime/engine/run.py) | [评分](cases/056/adopted/runtime/scoring/formal.py) | — |
| 057 | [adopted](cases/057/adopted/manifest.json) | [庭审](cases/057/adopted/runtime/engine/run.py) | [评分](cases/057/adopted/runtime/scoring/formal.py) | — |
| 058 | [adopted](cases/058/adopted/manifest.json) | [庭审](cases/058/adopted/runtime/engine/run.py) | [评分](cases/058/adopted/runtime/scoring/formal.py) | — |
| 059 | [adopted](cases/059/adopted/manifest.json) | [庭审](cases/059/adopted/runtime/engine/run.py) | [评分](cases/059/adopted/runtime/scoring/formal.py) | — |
| 069 | [adopted](cases/069/adopted/manifest.json) | [庭审](cases/069/adopted/runtime/benchmark/engine/run.py) | [评分](cases/069/adopted/runtime/benchmark/scoring/formal.py) | — |
| 070 | [adopted](cases/070/adopted/manifest.json) | [庭审](cases/070/adopted/runtime/benchmark/engine/run.py) | [评分](cases/070/adopted/runtime/benchmark/scoring/formal.py) | — |
