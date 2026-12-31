# OpenSquilla Contributors

OpenSquilla uses GitHub pull requests, commits, release notes, and this
human-readable ledger together for contributor attribution. This file records
release-surface community work that can be harder to see when a release is
squash-merged or replayed onto `main`.

## Attribution Repairs

### PR #46 release-candidate sync

The release-candidate sync in [#46](https://github.com/opensquilla/opensquilla/pull/46)
collapsed community-authored work from `dev` into
[2158f56](https://github.com/opensquilla/opensquilla/commit/2158f56c1a0684168a013b4b4846233977d0067b)
without co-author trailers for the human commit authors below. This ledger entry
repairs the project-facing attribution record without rewriting protected branch
history. Later suspected cases were rechecked separately; their human authors
are represented on `main` by equivalent authored commits and/or co-author
trailers.

| Contributor | Repaired attribution | Evidence |
| --- | --- | --- |
| [@openvictory](https://github.com/openvictory) | README update carried into the 0.2.0rc1 release candidate. | [#46](https://github.com/opensquilla/opensquilla/pull/46), [`ff4bbec9`](https://github.com/opensquilla/opensquilla/pull/46/commits/ff4bbec93523582d893c7123421f7dc292bb6e38) |
| [@nice-code-la](https://github.com/nice-code-la) | DeepSeek reasoning replay fixes, Moonshot/Kimi routing defaults, and migration-importer replay work. | [#46](https://github.com/opensquilla/opensquilla/pull/46), [`4791ca5e`](https://github.com/opensquilla/opensquilla/pull/46/commits/4791ca5e04cf959a1dd57a0b076d2945677b89ed), [`80d2c17e`](https://github.com/opensquilla/opensquilla/pull/46/commits/80d2c17e9a62cf7d1d0a77b90fb7780e602eb425), [`15db2577`](https://github.com/opensquilla/opensquilla/pull/46/commits/15db25776f2233819f4ac229dd04ad807c584e23), [`04999013`](https://github.com/opensquilla/opensquilla/pull/46/commits/049990130d3607f076d9650db3d8bd92addf5a48), [`0aa075ac`](https://github.com/opensquilla/opensquilla/pull/46/commits/0aa075ac9aa758ac7d8c07793199e50ddaaae59a), [`3edc56a6`](https://github.com/opensquilla/opensquilla/pull/46/commits/3edc56a66a1392cf029ca926ff101ebbf784b3df) |
| cwan0785 (commit author name; GitHub account: [@Anonymous-4427](https://github.com/Anonymous-4427)) | Host-execution grant handling, quoted chat attachment parsing, and provider/tool edge hardening. | [#46](https://github.com/opensquilla/opensquilla/pull/46), [`af600aa5`](https://github.com/opensquilla/opensquilla/pull/46/commits/af600aa5eacbd8e3264b7f4258402acbdaaa8c36), [`eacbb2fb`](https://github.com/opensquilla/opensquilla/pull/46/commits/eacbb2fbe08e67231b5c793090726693a327b769), [`e301ec76`](https://github.com/opensquilla/opensquilla/pull/46/commits/e301ec764c560f57bfd0e39f3387e42369d73a01) |
| [@ab2ence](https://github.com/ab2ence) | macOS Seatbelt backend execution, denial escalation, and release-candidate type-check cleanup. | [#46](https://github.com/opensquilla/opensquilla/pull/46), [`fb1e6225`](https://github.com/opensquilla/opensquilla/pull/46/commits/fb1e6225e4db9cb0801ea347a89c2066e3e0601b), [`f73ac3eb`](https://github.com/opensquilla/opensquilla/pull/46/commits/f73ac3eb0044c64c79cfd18f9ec03d1bba9128ff), [`cf3b046f`](https://github.com/opensquilla/opensquilla/pull/46/commits/cf3b046f42a42efc951320b0af80e9d066dcf7d2) |
| [@kimjune01](https://github.com/kimjune01) | Provider stream timeout cleanup fix that prevents double-closing provider streams. | [#46](https://github.com/opensquilla/opensquilla/pull/46), [`06e3126d`](https://github.com/opensquilla/opensquilla/pull/46/commits/06e3126d8ebda4ad4cf349ca7be0d0804e0c008d) |

## OpenSquilla 0.5.9

Thanks to the maintainers and community contributors whose work is included
since 0.5.8.

| Contributor | 0.5.9 contribution | Evidence |
| --- | --- | --- |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Update the multilingual installation guides and release records after the 0.5.8 publication. | [#2057](https://github.com/TokenRhythm/opensquilla/pull/2057) |

## OpenSquilla 0.5.8

Thanks to the maintainers and community contributors whose work is included
since 0.5.7. Historical attribution below remains unchanged.

| Contributor | 0.5.8 contribution | Evidence |
| --- | --- | --- |
| [@LiuXinchen1997](https://github.com/LiuXinchen1997) | Refresh local intent classification and model-tier routing. | [#2020](https://github.com/TokenRhythm/opensquilla/pull/2020), [#2043](https://github.com/TokenRhythm/opensquilla/pull/2043), [#2051](https://github.com/TokenRhythm/opensquilla/pull/2051), [#2052](https://github.com/TokenRhythm/opensquilla/pull/2052) |
| [@angri450](https://github.com/angri450) | Improve tool-detail scrolling and preserve running-turn order above queued follow-ups. | [#1985](https://github.com/TokenRhythm/opensquilla/pull/1985), [#1986](https://github.com/TokenRhythm/opensquilla/pull/1986) |
| [@fengchen122123-sudo](https://github.com/fengchen122123-sudo) | Synchronize translated README capability and installation guidance. | [#2001](https://github.com/TokenRhythm/opensquilla/pull/2001) |
| [@hejie905205173](https://github.com/hejie905205173) | Add Desktop TokenRhythm account sign-in, balance, and account-backed model and media access. | [#2008](https://github.com/TokenRhythm/opensquilla/pull/2008) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Improve compaction, long-session history pagination, and image routing continuity. | [#2007](https://github.com/TokenRhythm/opensquilla/pull/2007), [#2048](https://github.com/TokenRhythm/opensquilla/pull/2048), [#2055](https://github.com/TokenRhythm/opensquilla/pull/2055) |
| [@mirzasnowy](https://github.com/mirzasnowy) | Make CLI tables adapt to terminal width while preserving complete values. | [#2012](https://github.com/TokenRhythm/opensquilla/pull/2012) |
| [@pcbeingused333](https://github.com/pcbeingused333) | Mark incomplete activity snapshots and keep historical activity ordering accurate. | [#1958](https://github.com/TokenRhythm/opensquilla/pull/1958) |
| [@xh123637](https://github.com/xh123637) | Support adaptive thinking and fixed-sampling requests for newer Claude models. | [#2030](https://github.com/TokenRhythm/opensquilla/pull/2030) |

## OpenSquilla 0.5.7

Thanks to the maintainers and community contributors whose work is included
since 0.5.6. Historical attribution below remains unchanged.

| Contributor | 0.5.7 contribution | Evidence |
| --- | --- | --- |
| [@Kiuyor](https://github.com/Kiuyor) | Preserve user comments during configuration migration and expand the glossary. | [#1881](https://github.com/TokenRhythm/opensquilla/pull/1881), [#1879](https://github.com/TokenRhythm/opensquilla/pull/1879) |
| [@LIES225](https://github.com/LIES225) | Reject reversed stepped Cron ranges. | [#1944](https://github.com/TokenRhythm/opensquilla/pull/1944) |
| [@LiuXinchen1997](https://github.com/LiuXinchen1997) | Refresh routing presets and preserve upgraded model choices. | [#1963](https://github.com/TokenRhythm/opensquilla/pull/1963) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Video generation, embedded browser isolation, provider recovery, and Desktop reliability. | [#1893](https://github.com/TokenRhythm/opensquilla/pull/1893), [#1897](https://github.com/TokenRhythm/opensquilla/pull/1897), [#1972](https://github.com/TokenRhythm/opensquilla/pull/1972), [#1793](https://github.com/TokenRhythm/opensquilla/pull/1793) |
| [@openvictory](https://github.com/openvictory) | Keep forked conversations in their parent project. | [#1898](https://github.com/TokenRhythm/opensquilla/pull/1898) |
| [@pcbeingused333](https://github.com/pcbeingused333) | Improve composer history editing and update the default OpenAI image model. | [#1956](https://github.com/TokenRhythm/opensquilla/pull/1956), [#1943](https://github.com/TokenRhythm/opensquilla/pull/1943) |
| [@xiaohuzai](https://github.com/xiaohuzai) | Rich Markdown rendering, Mermaid diagrams, and streaming highlighting. | [#1886](https://github.com/TokenRhythm/opensquilla/pull/1886) |

## OpenSquilla 0.5.6

Thanks to the maintainers and community contributors whose work is included
since 0.5.5. Historical attribution below remains unchanged.

| Contributor | 0.5.6 contribution | Evidence |
| --- | --- | --- |
| [@angri450](https://github.com/angri450) | Scoped model thinking controls. | [#1830](https://github.com/TokenRhythm/opensquilla/pull/1830) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Built-in browser MCP and browser Workbench. | [#1823](https://github.com/TokenRhythm/opensquilla/pull/1823) |
| [@openvictory](https://github.com/openvictory) | Updated README benchmark evidence. | [#1855](https://github.com/TokenRhythm/opensquilla/pull/1855) |

## OpenSquilla 0.5.5

The 0.5.5 release records new human contributor work after the 0.5.4 stable
release. Evidence includes original contributions retained in integration
pull requests.

| Contributor | 0.5.5 contribution | Evidence |
| --- | --- | --- |
| [@Elioooon](https://github.com/Elioooon) | Gateway TCP port validation. | [#1540](https://github.com/TokenRhythm/opensquilla/pull/1540) |
| [@GuddXzy](https://github.com/GuddXzy) | Preserving skipped and failed replay states. | [#1562](https://github.com/TokenRhythm/opensquilla/pull/1562) |
| [@Kiuyor](https://github.com/Kiuyor) | Skill marketplace filtering stability. | [#1022](https://github.com/TokenRhythm/opensquilla/pull/1022) |
| [@Kuang-xianxin](https://github.com/Kuang-xianxin) | Protecting scheduled jobs from concurrent edits. | [#1576](https://github.com/TokenRhythm/opensquilla/pull/1576), [#1752](https://github.com/TokenRhythm/opensquilla/pull/1752) |
| [@LHMQ878](https://github.com/LHMQ878) | Preserving literal Python code in Windows shell execution. | [#1056](https://github.com/TokenRhythm/opensquilla/pull/1056) |
| [@Liu-RK](https://github.com/Liu-RK) | Progressive tool discovery, sandbox startup, compaction, and secret redaction. | [#1432](https://github.com/TokenRhythm/opensquilla/pull/1432), [#1450](https://github.com/TokenRhythm/opensquilla/pull/1450), [#1527](https://github.com/TokenRhythm/opensquilla/pull/1527), [#1575](https://github.com/TokenRhythm/opensquilla/pull/1575), [#1631](https://github.com/TokenRhythm/opensquilla/pull/1631), [#1671](https://github.com/TokenRhythm/opensquilla/pull/1671) |
| [@LiuXinchen1997](https://github.com/LiuXinchen1997) | The C5 multi-model fusion configuration and evaluation. | [#1709](https://github.com/TokenRhythm/opensquilla/pull/1709) |
| [@QinLuza](https://github.com/QinLuza) | Provider-aware automatic session naming. | [#1137](https://github.com/TokenRhythm/opensquilla/pull/1137) |
| [@Ramnath0521](https://github.com/Ramnath0521) | Matching session channel filters to their displayed source. | [#1600](https://github.com/TokenRhythm/opensquilla/pull/1600) |
| [@RickyYii](https://github.com/RickyYii) | CLI profile selection, configuration handling, and message-edit cancellation. | [#1410](https://github.com/TokenRhythm/opensquilla/pull/1410), [#1417](https://github.com/TokenRhythm/opensquilla/pull/1417), [#1418](https://github.com/TokenRhythm/opensquilla/pull/1418), [#1422](https://github.com/TokenRhythm/opensquilla/pull/1422) |
| [@ShaunMX](https://github.com/ShaunMX) | Provider attribution, Router configuration, and resilient patch placement. | [#1356](https://github.com/TokenRhythm/opensquilla/pull/1356), [#1357](https://github.com/TokenRhythm/opensquilla/pull/1357), [#1442](https://github.com/TokenRhythm/opensquilla/pull/1442), [#1532](https://github.com/TokenRhythm/opensquilla/pull/1532) |
| [@YIKUAIBANZI](https://github.com/YIKUAIBANZI) | Isolating compaction, preserving trusted proxy settings, and CLI validation. | [#1565](https://github.com/TokenRhythm/opensquilla/pull/1565), [#1679](https://github.com/TokenRhythm/opensquilla/pull/1679), [#1715](https://github.com/TokenRhythm/opensquilla/pull/1715) |
| [@freeaccount-create](https://github.com/freeaccount-create) | Safe Router recovery when removing the active provider. | [#1411](https://github.com/TokenRhythm/opensquilla/pull/1411) |
| [@kingxiao630](https://github.com/kingxiao630) | Completed Goal cleanup and model-capacity configuration. | [#1554](https://github.com/TokenRhythm/opensquilla/pull/1554), [#1682](https://github.com/TokenRhythm/opensquilla/pull/1682) |
| [@lifelmy](https://github.com/lifelmy) | Rejecting expired one-shot schedules. | [#1526](https://github.com/TokenRhythm/opensquilla/pull/1526), [#1684](https://github.com/TokenRhythm/opensquilla/pull/1684) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Chat and image continuity, provider recovery, Skills, Desktop reliability, and safer diagnostics. | [#1427](https://github.com/TokenRhythm/opensquilla/pull/1427), [#1430](https://github.com/TokenRhythm/opensquilla/pull/1430), [#1453](https://github.com/TokenRhythm/opensquilla/pull/1453), [#1457](https://github.com/TokenRhythm/opensquilla/pull/1457), [#1517](https://github.com/TokenRhythm/opensquilla/pull/1517), [#1577](https://github.com/TokenRhythm/opensquilla/pull/1577), [#1632](https://github.com/TokenRhythm/opensquilla/pull/1632), [#1652](https://github.com/TokenRhythm/opensquilla/pull/1652), [#1711](https://github.com/TokenRhythm/opensquilla/pull/1711), [#1712](https://github.com/TokenRhythm/opensquilla/pull/1712), [#1754](https://github.com/TokenRhythm/opensquilla/pull/1754) |
| [@lihongguang0014](https://github.com/lihongguang0014) | Safe Gateway abort handling during CLI cancellation. | [#1506](https://github.com/TokenRhythm/opensquilla/pull/1506) |
| [@mengchao99](https://github.com/mengchao99) | Large MCP stdio response support. | [#953](https://github.com/TokenRhythm/opensquilla/pull/953) |
| [@mikemikimike](https://github.com/mikemikimike) | Isolated Cron session protection and router-card replay recovery. | [#1547](https://github.com/TokenRhythm/opensquilla/pull/1547), [#1598](https://github.com/TokenRhythm/opensquilla/pull/1598); [`ef43e259`](https://github.com/TokenRhythm/opensquilla/commit/ef43e2595a3a4a628d4516cc08468387c46bfbeb) |
| [@openvictory](https://github.com/openvictory) | Clearer release-note navigation and technical report discovery. | [#1458](https://github.com/TokenRhythm/opensquilla/pull/1458), [#1459](https://github.com/TokenRhythm/opensquilla/pull/1459) |
| [@ptterjgf](https://github.com/ptterjgf) | Bounded CLI chat response waits and send recovery. | [#1692](https://github.com/TokenRhythm/opensquilla/pull/1692); [`bd9e3ad8`](https://github.com/TokenRhythm/opensquilla/commit/bd9e3ad82a848aa0713b5dd5f89d13f7e4de2ad8) |
| [@qiaoye2024](https://github.com/qiaoye2024) | Using the final request size during Ensemble recovery. | [#793](https://github.com/TokenRhythm/opensquilla/pull/793) |
| [@superbigcup325](https://github.com/superbigcup325) | Assistant sharing and channel-catalog localization. | [#1720](https://github.com/TokenRhythm/opensquilla/pull/1720) |
| [@wanglei1346](https://github.com/wanglei1346) | Gateway handshake and session-directory validation. | [#1585](https://github.com/TokenRhythm/opensquilla/pull/1585) |
| [@xiaohuzai](https://github.com/xiaohuzai) | Turn cancellation cleanup and explicitly allowed browser-extension access. | [#1548](https://github.com/TokenRhythm/opensquilla/pull/1548), [#1570](https://github.com/TokenRhythm/opensquilla/pull/1570) |

## OpenSquilla 0.5.4

The 0.5.4 release records new human contributor work after the 0.5.3 stable
release. Commit links are included when an integration pull request preserved
an original author whose GitHub identity was verified from the commit API.

| Contributor | 0.5.4 contribution | Evidence |
| --- | --- | --- |
| [@AmirF194](https://github.com/AmirF194) | Restricted Zhipu reasoning-dialect behavior to the official API root. | [`ac33132e`](https://github.com/opensquilla/opensquilla/commit/ac33132e584bc45f1a1d4d126cc4d394fd8df8f3), [#1193](https://github.com/opensquilla/opensquilla/pull/1193) |
| [@Kiuyor](https://github.com/Kiuyor) | Restored pasted Composer input when stale Windows IME state prevented Vue model synchronization. | [`c2bc8e57`](https://github.com/opensquilla/opensquilla/commit/c2bc8e57392539f5cf35a9d13de463792f383e07), [#1185](https://github.com/opensquilla/opensquilla/pull/1185) |
| [@Liu-RK](https://github.com/Liu-RK) | Improved public release hygiene by removing obsolete generated upgrade artifacts. | [#1267](https://github.com/opensquilla/opensquilla/pull/1267) |
| [@LiuXinchen1997](https://github.com/LiuXinchen1997) | Added the tier-level routing foundation incorporated into resilient C3 multi-model fusion. | [`b855538b`](https://github.com/opensquilla/opensquilla/pull/1199/commits/b855538bd0ddc30dcdff948882e363823f6d3114), [#1199](https://github.com/opensquilla/opensquilla/pull/1199) |
| [@Sanjays2402](https://github.com/Sanjays2402) | Made the first session search query include already-existing sessions. | [#1214](https://github.com/opensquilla/opensquilla/pull/1214) |
| [@ab2ence](https://github.com/ab2ence) | Added resilient C3 fusion and transactional Ensemble fallback, isolated provider-private state, enabled verified Qwen prompt caching, corrected zero-ledger display and continuation usage, and refined sidebar interactions. | [#1199](https://github.com/opensquilla/opensquilla/pull/1199), [#1226](https://github.com/opensquilla/opensquilla/pull/1226), [#1254](https://github.com/opensquilla/opensquilla/pull/1254), [#1270](https://github.com/opensquilla/opensquilla/pull/1270), [#1299](https://github.com/opensquilla/opensquilla/pull/1299), [#1300](https://github.com/opensquilla/opensquilla/pull/1300) |
| [@freeaccount-create](https://github.com/freeaccount-create) | Made the `create_csv` tool schema compatible with Gemini. | [#1264](https://github.com/opensquilla/opensquilla/pull/1264) |
| [@jiaoqingrui](https://github.com/jiaoqingrui) | Used the clearer token label in Ensemble traces. | [#1350](https://github.com/opensquilla/opensquilla/pull/1350) |
| [@kriptoburak](https://github.com/kriptoburak) | Verified Skill digests through catalog paths. | [#1367](https://github.com/opensquilla/opensquilla/pull/1367) |
| [@lifelmy](https://github.com/lifelmy) | Preserved routed per-model cost breakdowns in the CLI. | [#1215](https://github.com/opensquilla/opensquilla/pull/1215) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Improved chat continuity, streaming and steering recovery, attachment routing and workspace materialization, Desktop startup, task process ownership, session pagination, provider handling, and CLI reliability. | [#1179](https://github.com/opensquilla/opensquilla/pull/1179), [#1190](https://github.com/opensquilla/opensquilla/pull/1190), [#1195](https://github.com/opensquilla/opensquilla/pull/1195), [#1196](https://github.com/opensquilla/opensquilla/pull/1196), [#1252](https://github.com/opensquilla/opensquilla/pull/1252), [#1269](https://github.com/opensquilla/opensquilla/pull/1269), [#1303](https://github.com/opensquilla/opensquilla/pull/1303), [#1305](https://github.com/opensquilla/opensquilla/pull/1305), [#1307](https://github.com/opensquilla/opensquilla/pull/1307), [#1336](https://github.com/opensquilla/opensquilla/pull/1336), [#1342](https://github.com/opensquilla/opensquilla/pull/1342), [#1344](https://github.com/opensquilla/opensquilla/pull/1344), [#1355](https://github.com/opensquilla/opensquilla/pull/1355) |
| [@openvictory](https://github.com/openvictory) | Added the English and Chinese technical report PDFs and announced them in the project READMEs. | [#1351](https://github.com/opensquilla/opensquilla/pull/1351) |
| [@shixi-li](https://github.com/shixi-li) | Fixed Ensemble aggregator timeout fallback behavior. | [`7cc10609`](https://github.com/opensquilla/opensquilla/commit/7cc106093a2e9f24ccb2da977bbdcb1f64160e6e), [#1184](https://github.com/opensquilla/opensquilla/pull/1184) |
| [@xfjsssq](https://github.com/xfjsssq) | Allowed unknown slash-prefixed text to be sent as a normal message. | [#1176](https://github.com/opensquilla/opensquilla/pull/1176) |

## OpenSquilla 0.5.3

The 0.5.3 maintenance release records new human contributor work after the
0.5.2 stable release.

| Contributor | 0.5.3 contribution | Evidence |
| --- | --- | --- |
| [@249469326i-lang](https://github.com/249469326i-lang) | Localized remaining chat-interface strings. | [#1043](https://github.com/opensquilla/opensquilla/pull/1043) |
| [@HuaXiawithMoon](https://github.com/HuaXiawithMoon) | Improved durable project steering, pending queues, assistant-answer presentation, reasoning aliases, compaction liveness, schedules, replay, and tool activity. | [#948](https://github.com/opensquilla/opensquilla/pull/948), [#973](https://github.com/opensquilla/opensquilla/pull/973), [#1093](https://github.com/opensquilla/opensquilla/pull/1093), [#1094](https://github.com/opensquilla/opensquilla/pull/1094), [#1098](https://github.com/opensquilla/opensquilla/pull/1098), [#1147](https://github.com/opensquilla/opensquilla/pull/1147), [#1155](https://github.com/opensquilla/opensquilla/pull/1155) |
| [@Kiuyor](https://github.com/Kiuyor) | Prevented editing an active message while it is streaming. | [#1006](https://github.com/opensquilla/opensquilla/pull/1006) |
| [@LHMQ878](https://github.com/LHMQ878) | Preserved billed usage receipts on error paths. | [#1058](https://github.com/opensquilla/opensquilla/pull/1058) |
| [@Liu-RK](https://github.com/Liu-RK) | Improved Sandbox settings reliability and organized sidebar peer sections. | [#1032](https://github.com/opensquilla/opensquilla/pull/1032), [#1154](https://github.com/opensquilla/opensquilla/pull/1154) |
| [@RickyYii](https://github.com/RickyYii) | Hardened network posture, Skills source warnings, Markdown rendering, schedules, provider idle handling, TOML parsing, and runtime monitoring. | [#815](https://github.com/opensquilla/opensquilla/pull/815), [#816](https://github.com/opensquilla/opensquilla/pull/816), [#1082](https://github.com/opensquilla/opensquilla/pull/1082), [#1109](https://github.com/opensquilla/opensquilla/pull/1109), [#1110](https://github.com/opensquilla/opensquilla/pull/1110), [#1111](https://github.com/opensquilla/opensquilla/pull/1111), [#1121](https://github.com/opensquilla/opensquilla/pull/1121), [#1142](https://github.com/opensquilla/opensquilla/pull/1142) |
| [@Saul-Soul](https://github.com/Saul-Soul) | Added the floating, collapsible chat composer. | [#1070](https://github.com/opensquilla/opensquilla/pull/1070) |
| [@TUOXI293](https://github.com/TUOXI293) | Improved Cron workspace reliability and added inline MetaSkill requests. | [#892](https://github.com/opensquilla/opensquilla/pull/892), [#1024](https://github.com/opensquilla/opensquilla/pull/1024) |
| [@anujbolewar](https://github.com/anujbolewar) | Made `apply_patch` whitespace handling more tolerant. | [#957](https://github.com/opensquilla/opensquilla/pull/957) |
| [@freeaccount-create](https://github.com/freeaccount-create) | Improved Desktop icons, renderer error containment, and flattened tool markers. | [#983](https://github.com/opensquilla/opensquilla/pull/983), [#996](https://github.com/opensquilla/opensquilla/pull/996), [#1153](https://github.com/opensquilla/opensquilla/pull/1153) |
| [@iamasly](https://github.com/iamasly) | Forwarded renderer console and crash diagnostics to Desktop logs. | [#994](https://github.com/opensquilla/opensquilla/pull/994) |
| [@jiaoqingrui](https://github.com/jiaoqingrui) | Strengthened recovery governance, connection stability, and OSS-first update checksum verification. | [#925](https://github.com/opensquilla/opensquilla/pull/925), [#927](https://github.com/opensquilla/opensquilla/pull/927), [#968](https://github.com/opensquilla/opensquilla/pull/968) |
| [@lihongguang-0014](https://github.com/lihongguang-0014) | Improved chat creation, artifact publication, subagent titles, schedules, profile locking and targeting, logging, and header presentation. | [#1124](https://github.com/opensquilla/opensquilla/pull/1124), [#1125](https://github.com/opensquilla/opensquilla/pull/1125), [#1136](https://github.com/opensquilla/opensquilla/pull/1136), [#1138](https://github.com/opensquilla/opensquilla/pull/1138), [#1139](https://github.com/opensquilla/opensquilla/pull/1139), [#1144](https://github.com/opensquilla/opensquilla/pull/1144), [#1152](https://github.com/opensquilla/opensquilla/pull/1152), [#1158](https://github.com/opensquilla/opensquilla/pull/1158) |
| [@wade19990814-hue](https://github.com/wade19990814-hue) | Contributed the original Goal product direction and channel session rename/delete behavior. | [#1025](https://github.com/opensquilla/opensquilla/pull/1025), [#1066](https://github.com/opensquilla/opensquilla/pull/1066), [#1135](https://github.com/opensquilla/opensquilla/pull/1135) |
| [@weiconghe](https://github.com/weiconghe) | Added the overview session count. | [#1123](https://github.com/opensquilla/opensquilla/pull/1123) |

## OpenSquilla 0.5.2

The 0.5.2 maintenance release records new human contributor work after the
0.5.1 stable release.

| Contributor | 0.5.2 contribution | Evidence |
| --- | --- | --- |
| [@jiaoqingrui](https://github.com/jiaoqingrui) | Improved Desktop and Gateway startup, recovery and historical usage reliability, activity timing, custom-provider settings, and Windows sandbox setup. | [#877](https://github.com/opensquilla/opensquilla/pull/877), [#882](https://github.com/opensquilla/opensquilla/pull/882), [#884](https://github.com/opensquilla/opensquilla/pull/884), [#886](https://github.com/opensquilla/opensquilla/pull/886), [#890](https://github.com/opensquilla/opensquilla/pull/890), [#891](https://github.com/opensquilla/opensquilla/pull/891), [#897](https://github.com/opensquilla/opensquilla/pull/897), [#903](https://github.com/opensquilla/opensquilla/pull/903) |
| [@Liu-RK](https://github.com/Liu-RK) | Brought the Desktop project picker into parity with the Web picker. | [#887](https://github.com/opensquilla/opensquilla/pull/887) |
| [@joyfan621-png](https://github.com/joyfan621-png) | Improved provider onboarding and assistant usage presentation. | [#901](https://github.com/opensquilla/opensquilla/pull/901) |

## OpenSquilla 0.5.1

The 0.5.1 maintenance release records new human contributor work after the
0.5.0 stable release.

| Contributor | 0.5.1 contribution | Evidence |
| --- | --- | --- |
| [@joyfan621-png](https://github.com/joyfan621-png) | Improved Desktop onboarding and startup presentation, project and chat UX, provider settings, and Settings overlay behavior. | [#819](https://github.com/opensquilla/opensquilla/pull/819), [#832](https://github.com/opensquilla/opensquilla/pull/832), [#836](https://github.com/opensquilla/opensquilla/pull/836), [#838](https://github.com/opensquilla/opensquilla/pull/838), [#856](https://github.com/opensquilla/opensquilla/pull/856), [#868](https://github.com/opensquilla/opensquilla/pull/868) |
| [@jiaoqingrui](https://github.com/jiaoqingrui) | Added Desktop deep linking and consolidated recovery profiles without discarding existing recovery data. | [#800](https://github.com/opensquilla/opensquilla/pull/800), [#828](https://github.com/opensquilla/opensquilla/pull/828), [#864](https://github.com/opensquilla/opensquilla/pull/864) |
| [@shixi-li](https://github.com/shixi-li) | Corrected subagent usage rollup into the parent turn. | [#845](https://github.com/opensquilla/opensquilla/pull/845) |
| [@Liu-RK](https://github.com/Liu-RK) | Added and hardened project workspaces, improved the macOS project picker, and fixed frozen Windows gateway sandbox setup paths. | [#831](https://github.com/opensquilla/opensquilla/pull/831), [#850](https://github.com/opensquilla/opensquilla/pull/850), [#851](https://github.com/opensquilla/opensquilla/pull/851), [#857](https://github.com/opensquilla/opensquilla/pull/857) |
| [@RickyYii](https://github.com/RickyYii) | Isolated ambient proxy state from direct-upstream sandbox checks. | [#817](https://github.com/opensquilla/opensquilla/pull/817) |
| [@HuaXiawithMoon](https://github.com/HuaXiawithMoon) | Propagated reasoning levels through direct and custom Model Ensemble paths. | [#797](https://github.com/opensquilla/opensquilla/pull/797) |
| [@TUOXI293](https://github.com/TUOXI293) | Refined Cron, Skills, and MetaSkill workflows. | [#829](https://github.com/opensquilla/opensquilla/pull/829) |
| [@JarvisPei](https://github.com/JarvisPei) | Added safe audio configuration, corrected gateway tool capabilities, and prevented gateway self-termination through Shell tools. | [#821](https://github.com/opensquilla/opensquilla/pull/821), [#822](https://github.com/opensquilla/opensquilla/pull/822) |

## OpenSquilla 0.5.0

The 0.5.0 stable release records new human contributor work after the 0.5.0
Preview 4 release. The published 0.5.0 release notes additionally thank every
contributor across the full 0.4.1 → 0.5.0 range; the per-preview sections
below keep the detailed evidence for work that shipped in Previews 1–4.

| Contributor | 0.5.0 contribution | Evidence |
| --- | --- | --- |
| [@jiaoqingrui](https://github.com/jiaoqingrui) | Unified channel platform workflows with hardened heartbeat delivery, and added daily usage reporting. | [#763](https://github.com/opensquilla/opensquilla/pull/763), [#736](https://github.com/opensquilla/opensquilla/pull/736) |
| [@Liu-RK](https://github.com/Liu-RK) | Aligned managed sandbox elevation, Full Host propagation, and workspace sessions, and aligned CodeTask with sandbox-off host access. | [#544](https://github.com/opensquilla/opensquilla/pull/544), [#669](https://github.com/opensquilla/opensquilla/pull/669) |
| [@LiuXinchen1997](https://github.com/LiuXinchen1997) | Optimized Model Ensemble quorum latency and timeouts. | [#704](https://github.com/opensquilla/opensquilla/pull/704) |
| [@nankingjing](https://github.com/nankingjing) | Hardened atomic file writes and failure cleanup. | [#594](https://github.com/opensquilla/opensquilla/pull/594) |
| [@nice-code-la](https://github.com/nice-code-la) | Published stable OSS installer aliases for the release mirror. | [#664](https://github.com/opensquilla/opensquilla/pull/664) |
| [@openvictory](https://github.com/openvictory) | Announced the Agentic Routing report's arXiv release in the README News section. | [#667](https://github.com/opensquilla/opensquilla/pull/667) |

## OpenSquilla 0.5.0rc4

The 0.5.0 Preview 4 release records new human contributor work after the
0.5.0 Preview 3 release. Contributors who also appeared in an earlier release
are included only for new work in this release range.

| Contributor | 0.5.0 Preview 4 contribution | Evidence |
| --- | --- | --- |
| [@HuaXiawithMoon](https://github.com/HuaXiawithMoon) | Replaced competing WeCom WebSocket heartbeats with the application-level heartbeat so connections remain stable. | [#582](https://github.com/opensquilla/opensquilla/pull/582) |
| [@ab2ence](https://github.com/ab2ence) | Restructured Model Ensemble guidance around clear static lineups and dynamic routing choices. | [#586](https://github.com/opensquilla/opensquilla/pull/586) |
| [@nice-code-la](https://github.com/nice-code-la) | Added the Alibaba Cloud OSS release mirror and its stable browser download page. | [#588](https://github.com/opensquilla/opensquilla/pull/588), [#636](https://github.com/opensquilla/opensquilla/pull/636) |
| [@nankingjing](https://github.com/nankingjing) | Hardened low-level transport, child-process, SQLite extension, and checkpoint failure handling. | [#598](https://github.com/opensquilla/opensquilla/pull/598) |

## OpenSquilla 0.5.0rc3

The 0.5.0 Preview 3 release records new human contributor work after the
0.5.0 Preview 2 release. It intentionally does not repeat contributors whose
new work is not present in this release range.

| Contributor | 0.5.0 Preview 3 contribution | Evidence |
| --- | --- | --- |
| [@ab2ence](https://github.com/ab2ence) | Fixed desktop gateway boot recovery so the packaged client can recover cleanly from failed startup. | [#491](https://github.com/opensquilla/opensquilla/pull/491) |
| [@JarvisPei](https://github.com/JarvisPei) | Corrected desktop OS-language resolution and added the opt-in Control UI background-music player. | [#550](https://github.com/opensquilla/opensquilla/pull/550), [#556](https://github.com/opensquilla/opensquilla/pull/556) |
| [@labulalala](https://github.com/labulalala) | Improved Windows source-installer PATH setup and added actionable shell guidance. | [#502](https://github.com/opensquilla/opensquilla/pull/502) |
| [@Liu-RK](https://github.com/Liu-RK) | Fixed Control UI token deep links and zero-output chat turns, and aligned sandbox file-access approvals. | [#486](https://github.com/opensquilla/opensquilla/pull/486), [#506](https://github.com/opensquilla/opensquilla/pull/506), [#526](https://github.com/opensquilla/opensquilla/pull/526) |
| [@lyteen](https://github.com/lyteen) | Contributed the original router self-learning work adopted and hardened for the opt-in feedback and retraining loop. | [#212](https://github.com/opensquilla/opensquilla/pull/212), [#511](https://github.com/opensquilla/opensquilla/pull/511) |
| [@nice-code-la](https://github.com/nice-code-la) | Added verified Squilla Router presets for coding providers. | [#560](https://github.com/opensquilla/opensquilla/pull/560) |
| [@TUOXI293](https://github.com/TUOXI293) | Improved chat scroll retention, code and skill-detail copy/inspection, compact tool traces, the Electron dark title bar, and Windows native-theme behavior. | [#487](https://github.com/opensquilla/opensquilla/pull/487), [#488](https://github.com/opensquilla/opensquilla/pull/488), [#509](https://github.com/opensquilla/opensquilla/pull/509), [#516](https://github.com/opensquilla/opensquilla/pull/516), [#524](https://github.com/opensquilla/opensquilla/pull/524), [#545](https://github.com/opensquilla/opensquilla/pull/545) |

## OpenSquilla 0.5.0rc2

The 0.5.0 Preview 2 release records new human contributor work after the
0.5.0 Preview 1 release. It intentionally does not repeat the earlier 0.5.0rc1
or 0.4.x contributor lists.

| Contributor | 0.5.0 Preview 2 contribution | Evidence |
| --- | --- | --- |
| [@HuaXiawithMoon](https://github.com/HuaXiawithMoon) | Kept `code-task` build scaffolding non-interactive by switching the runner-owned Electron/Vite scaffold to the package-supported skip flag. | [#473](https://github.com/opensquilla/opensquilla/pull/473) |

## OpenSquilla 0.5.0rc1

The 0.5.0 Preview 1 release records new human contributor work after the
0.4.1 release. It intentionally does not repeat the earlier 0.4.x contributor
lists.

| Contributor | 0.5.0 Preview 1 contribution | Evidence |
| --- | --- | --- |
| [@ab2ence](https://github.com/ab2ence) | Added drag-and-drop attachments, dynamic Model Ensemble routing, and ensemble timeout tuning. | [#388](https://github.com/opensquilla/opensquilla/pull/388), [`bc9ab2fe`](https://github.com/opensquilla/opensquilla/commit/bc9ab2fe), [#454](https://github.com/opensquilla/opensquilla/pull/454) |
| [@Liu-RK](https://github.com/Liu-RK) | Aligned sandbox run-mode authorization and approval behavior, then fixed managed execution host routing. | [#412](https://github.com/opensquilla/opensquilla/pull/412), [#450](https://github.com/opensquilla/opensquilla/pull/450) |
| [@TUOXI293](https://github.com/TUOXI293) | Added image preview navigation. | [#447](https://github.com/opensquilla/opensquilla/pull/447) |
| [@tqangxl](https://github.com/tqangxl) | Improved gateway lifecycle conflict diagnostics and promoted SQLAlchemy to a core dependency. | [`1fede3ea`](https://github.com/opensquilla/opensquilla/commit/1fede3ea), [`eb6776f2`](https://github.com/opensquilla/opensquilla/commit/eb6776f2) |
| [@HuaXiawithMoon](https://github.com/HuaXiawithMoon) | Fixed WeCom AI Bot websocket mode. | [`94e4b1c1`](https://github.com/opensquilla/opensquilla/commit/94e4b1c1) |

## OpenSquilla 0.4.1

The 0.4.1 release records new human contributor work after the 0.4.0
attribution ledger was merged. It intentionally does not repeat the larger
0.4.0 contributor list.

| Contributor | 0.4.1 contribution | Evidence |
| --- | --- | --- |
| [@ab2ence](https://github.com/ab2ence) | Hardened install telemetry so CI and test environments are not counted as installs, and allowed desktop HTML artifacts to open natively. | [#348](https://github.com/opensquilla/opensquilla/pull/348), [#355](https://github.com/opensquilla/opensquilla/pull/355) |

## OpenSquilla 0.4.0

The 0.4.0 release is prepared from current `dev` after `v0.3.1`. This section
records non-Open-Squilla contributor work with pull-request evidence in that
range. Some work was replayed or carried through Open-Squilla integration pull
requests; those rows name the original contributor and cite both the original
pull request and the integration pull request when useful.

| Contributor | 0.4.0 contribution | Evidence |
| --- | --- | --- |
| [@ab2ence](https://github.com/ab2ence) | Control UI migration and stabilization work, share-image export, Web Chat slash-input handling, bundled AwesomeWebpage MetaSkill work, the Coding mode toggle, and desktop gateway startup plus install telemetry hardening carried into `dev`. | [#264](https://github.com/opensquilla/opensquilla/pull/264), [#274](https://github.com/opensquilla/opensquilla/pull/274), [#177](https://github.com/opensquilla/opensquilla/pull/177), [#173](https://github.com/opensquilla/opensquilla/pull/173), [#313](https://github.com/opensquilla/opensquilla/pull/313), [#320](https://github.com/opensquilla/opensquilla/pull/320) |
| [@myz-ah](https://github.com/myz-ah) | Added the `code-task` workflow for isolated, runner-verified code changes behind Coding mode and improved Web UI LaTeX formula rendering. | [#311](https://github.com/opensquilla/opensquilla/pull/311), [#318](https://github.com/opensquilla/opensquilla/pull/318) |
| [@nice-code-la](https://github.com/nice-code-la) | Skills readiness in the Web UI, MetaSkill progress and clarification UX, manual-only `/meta` behavior, scoped MetaSkill run-history reads, router fallback/default refresh work, image follow-up routing gates, from-scratch `code-task` build support, and MetaSkill clarify resume feedback. | [#184](https://github.com/opensquilla/opensquilla/pull/184), [#222](https://github.com/opensquilla/opensquilla/pull/222), [#243](https://github.com/opensquilla/opensquilla/pull/243), [#253](https://github.com/opensquilla/opensquilla/pull/253), [#261](https://github.com/opensquilla/opensquilla/pull/261) carried through [#297](https://github.com/opensquilla/opensquilla/pull/297), [#272](https://github.com/opensquilla/opensquilla/pull/272), [#279](https://github.com/opensquilla/opensquilla/pull/279) carried through [#297](https://github.com/opensquilla/opensquilla/pull/297), [#321](https://github.com/opensquilla/opensquilla/pull/321), [#323](https://github.com/opensquilla/opensquilla/pull/323) |
| [@openvictory](https://github.com/openvictory) | Skill API-key resolution fallback plus MetaSkill run-history and rescue-action Control UI work carried through the session-contract Control UI integration. | [#183](https://github.com/opensquilla/opensquilla/pull/183), [#264](https://github.com/opensquilla/opensquilla/pull/264) |
| [@Liu-RK](https://github.com/Liu-RK) | Overhauled sandbox run modes and managed access controls, then refactored sandbox run modes across Windows and Linux. | [#189](https://github.com/opensquilla/opensquilla/pull/189), [#230](https://github.com/opensquilla/opensquilla/pull/230) |
| [@weiconghe](https://github.com/weiconghe) | Preserved and replayed Gemini `thought_signature` metadata across provider tool-call turns. | [#312](https://github.com/opensquilla/opensquilla/pull/312) |
| [@changquanyou](https://github.com/changquanyou) | Accepted no-space SSE `data:` lines and improved managed-layer MetaSkill inspection. | [#214](https://github.com/opensquilla/opensquilla/pull/214) |
| [@nkgotcode](https://github.com/nkgotcode) | Fixed DOCX `skill_exec` export behavior. | [#262](https://github.com/opensquilla/opensquilla/pull/262) |
| [@C1-BA-B1-F3](https://github.com/C1-BA-B1-F3) | Made SSRF fake-IP DNS blocks actionable for operators. | [#298](https://github.com/opensquilla/opensquilla/pull/298) carried through [#309](https://github.com/opensquilla/opensquilla/pull/309) and [#310](https://github.com/opensquilla/opensquilla/pull/310) |
| [@BlueOcean223](https://github.com/BlueOcean223) | Reset TUI EOF state on cached reentry. | [#203](https://github.com/opensquilla/opensquilla/pull/203) |
| [@szdtzpj](https://github.com/szdtzpj) | Fixed environment test precedence and the TUI abort hook. | [#176](https://github.com/opensquilla/opensquilla/pull/176) |
| [@lose4578](https://github.com/lose4578) | Submitted the OpenTUI scrollback-native frontend work carried into the 0.4.0 preview backend. | [#182](https://github.com/opensquilla/opensquilla/pull/182) carried through [#277](https://github.com/opensquilla/opensquilla/pull/277) |
| cwan0785 (commit author name; GitHub account: [@Anonymous-4427](https://github.com/Anonymous-4427)) | Authored OpenTUI preview backend implementation commits carried into the 0.4.0 preview backend. | [#182](https://github.com/opensquilla/opensquilla/pull/182) carried through [#277](https://github.com/opensquilla/opensquilla/pull/277) |

## OpenSquilla 0.3.1

The 0.3.1 release is prepared as a release-surface replay from `dev` onto the
stable `main` release ledger. Some community work in the release window was
already represented by earlier `main` attribution work; this section records
the 0.3.1-specific community contributions acknowledged in the release notes.

| Contributor | 0.3.1 contribution | Evidence |
| --- | --- | --- |
| [@openvictory](https://github.com/openvictory) | Visible running-state feedback plus short-drama and media helper workflows. | [#123](https://github.com/opensquilla/opensquilla/pull/123), [#133](https://github.com/opensquilla/opensquilla/pull/133), [#137](https://github.com/opensquilla/opensquilla/pull/137) |
| [@freeaccount-create](https://github.com/freeaccount-create) | Slack Socket Mode and self-targeting replies for channel workflows. | [#142](https://github.com/opensquilla/opensquilla/pull/142) |
| [@ruhook](https://github.com/ruhook) | Submitted the WebChat user-message newline preservation pull request. | [#124](https://github.com/opensquilla/opensquilla/pull/124) |
| [@qq712696307](https://github.com/qq712696307) | Authored the commit in #124 that preserved user-message newlines in WebChat. | [#124](https://github.com/opensquilla/opensquilla/pull/124) |
| [@Cola-Alex](https://github.com/Cola-Alex) | Increased tokenjuice summarize and failure-context windows for fallback tool-result projection. | [#143](https://github.com/opensquilla/opensquilla/pull/143) |
| [@nice-code-la](https://github.com/nice-code-la) | Voice workflow usability and clarification-pause resume behavior. | [#165](https://github.com/opensquilla/opensquilla/pull/165), [#166](https://github.com/opensquilla/opensquilla/pull/166) |

## OpenSquilla 0.3.0

The 0.3.0 release reached `main` through release synchronization after work had
landed through `dev` and integration branches. That compressed the default
branch commit history, so the following community contributions are recorded
explicitly here.

| Contributor | 0.3.0 contribution | Evidence |
| --- | --- | --- |
| [@ab2ence](https://github.com/ab2ence) | Tokenjuice tool-result compression and canonical projection, memory dream consolidation, chat streaming restore work, and cross-platform CI hardening. | [#56](https://github.com/opensquilla/opensquilla/pull/56), [#61](https://github.com/opensquilla/opensquilla/pull/61), [#81](https://github.com/opensquilla/opensquilla/pull/81), [#88](https://github.com/opensquilla/opensquilla/pull/88), [#109](https://github.com/opensquilla/opensquilla/pull/109) |
| [@lose4578](https://github.com/lose4578) | Submitted the TUI backend/runtime foundation pull request. | [#80](https://github.com/opensquilla/opensquilla/pull/80) |
| cwan0785 (commit author name; GitHub account: [@Anonymous-4427](https://github.com/Anonymous-4427)) | Authored the TUI backend/runtime extraction commits behind the foundation pull request. | [#80](https://github.com/opensquilla/opensquilla/pull/80) |
| [@nice-code-la](https://github.com/nice-code-la) | MetaSkill orchestration, router-control replay and hold behavior, retained high-value MetaSkill routing, lifestyle MetaSkill cleanup, and live MetaSkill execution hardening. | [#82](https://github.com/opensquilla/opensquilla/pull/82), [#93](https://github.com/opensquilla/opensquilla/pull/93), [#96](https://github.com/opensquilla/opensquilla/pull/96), [#110](https://github.com/opensquilla/opensquilla/pull/110), [#114](https://github.com/opensquilla/opensquilla/pull/114) replayed through [#115](https://github.com/opensquilla/opensquilla/pull/115), [#119](https://github.com/opensquilla/opensquilla/pull/119) |
| [@openvictory](https://github.com/openvictory) | UTF-8 migration loading fix for yoyo migrations on Windows locales, plus follow-up release-gate alignment. | [#116](https://github.com/opensquilla/opensquilla/pull/116) |

## Attribution Practice

When maintainer cleanup, replay, or squash merging collapses contributor
commits, the final non-empty commit should preserve each human contributor with
`Co-authored-by:` trailers that use GitHub-associated email addresses. Preserve
pull request author attribution and commit author attribution separately when
they differ.
