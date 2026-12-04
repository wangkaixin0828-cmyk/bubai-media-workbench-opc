# 接通自己的 DSH 岗位

在学员电脑上先装好 2.0 使用的 DSH 和数字岗位。确认目标群里有同名岗位，该岗位的工作目录与工作台的业务知识库相同。每个匹配应当唯一。工作台默认使用手动任务卡。

1. 在启动器使用的本机配置中将 `dsh.enabled` 设为 `true`，填写 `dsh.groupName`。按需要填写 `dsh.stateFile`、`dsh.exePath` 和 `dsh.bridgePort`。先启动或重启工作台，使它生成本机交接密钥。
2. 使用支持本地 bundle 的 DSH 将本目录加载到有 DS Bot 的活动 profile。本目录包含模块、package.json 和 cordis.patch.yml。只在自己的账户和 profile 上操作。组件依赖 DSH 提供的 connection、webServer 和 DS Bot 的 state、send 接口。
3. 使用支持本地 Cordis overlay 的桌面版本，也可以在安装包根目录运行 `runtime\python.exe adapters\dsh\profile_patch.py`，得到指向本机 index.mjs 的单个 YAML 列表项。先备份活动 profile 的 cordis.patch.yml，在其顶层列表末尾加入生成的条目，检查 student-handoff 只出现一次，随后正常重启 DSH。更换安装目录时需要更新该条目。恢复备份可撤回此次加载。使用自定义工作台配置时，给 DSH 进程设置 STUDENT_WORKBENCH_CONFIG 为同一配置文件的绝对路径，再启动 DSH。
4. 在工作台创建一张测试任务，选一个岗位，点交接。在该岗位对话里核对任务编号，完成后写入任务卡指定的回执位置，再回到工作台核对。遇到“发送结果待核对”时先看岗位对话，避免重复发。手机配对与 DSH 授权分别在本机完成。

默认桌面、桥接端口分别为 18646、18647。桥接仅监听回环地址。密钥存于个人配置旁的 .state 目录，源码和安装包均不携带学员密钥。

不同 DSH 版本的扩展加载方式会有差异。验收顺序依次为插件装载、读到指定群与岗位、一次真实派单、回执回读。遇到不兼容的版本时可以继续使用任务卡和手动交接。
