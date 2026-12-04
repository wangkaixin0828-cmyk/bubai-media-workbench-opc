---
name: workbench-connect
description: 为一人公司工作台接入本机 Obsidian 资料库、个人笔记、素材目录和可选 DSH 岗位。当用户要初始化工作台、核对接入路径、更换本机配置或排查资料找不到时使用。一般写作、阅读和发任务时无需自动调用。
---

# 接入一人公司工作台

先确认用户要初始化、检查还是变更，并核对可用的工作台根目录和本机 JSON 配置位置。Windows 启动器默认读取 `%LOCALAPPDATA%/OneCompanyWorkbench/workbench.json`，也可显式指定配置。脚本随本 Skill 一起安装，使用本机 Python 运行。本 Skill 可在没有工作台源码的情况下初始化和验证配置。

## 核对资料

- `vaultDir` 是工作台读取的业务 Markdown 知识库。使用 Obsidian 时，选择库的根目录。
- `projectDir` 是业务库内与选题、文案、规则和岗位对应的相对目录。
- `mediaDir` 提供初始媒体根目录，工作台默认使用其下的 `素材库` 和 `成片库`。已有独立本机文件夹时，在电脑端安排用户到「拍摄与剪辑」分别更换目录并核对。工作台会保留这些本机选择，新任务采用当前路径，已有任务仍引用原路径。
- `personalVaultDir` 是可选的随写个人镜像库。希望将手动同步的随写同时存入自己的个人 Obsidian 库时，填写该库根目录。省略该字段时只存业务库。
- `dsh.enabled` 默认关闭。已有兼容 DSH 与学员自己的岗位和群时，再由学员开启并试验。其余情况可使用任务卡与复制指令手动交接。

## 运行本机脚本

以下 `scripts/workbench_config.py` 从本 Skill 目录定位。优先使用已解压工作台的 `runtime/python.exe`。只有 GitHub 源代码时也可用现有 Python 运行。先预览，核对工作台名称、路径和交接模式，再按用户已授权的范围写入配置。

```powershell
& "C:/Workspaces/学员工作台/runtime/python.exe" scripts/workbench_config.py init --config "C:/Workspaces/我的工作台/workbench.json" --name "小林的工作台" --vault "D:/我的知识库" --project "01-Projects/我的一人公司" --media "D:/我的素材和成片" --no-demo --dry-run
```

新配置用相同参数去掉 `--dry-run` 建立。脚本会保留已有文件，相同配置重复运行成功。调整已有配置时，先逐项对照用户提供的路径，保留其他字段，再做最少字段更改。相对路径从配置文件所在目录计算，`projectDir` 从业务库根目录计算。校验配置使用下列命令。

```powershell
& "C:/Workspaces/学员工作台/runtime/python.exe" scripts/workbench_config.py validate --config "C:/Workspaces/我的工作台/workbench.json"
```

目录未创建时会显示需要初始化的提示。选择一个来自已授权资料的样本，用工作台的对应页面确认能看到它。要核对回写时，在确认的测试目录中创建专用测试稿，再从工作台和 Obsidian 双向核对。报告实际显示、实际保存和未验证的部分。把真实资料保留在用户选择的目录，分享时只用示例配置与合成资料。

## 接入工作台之外的资料

如果 2.0 使用奥克西或其他工具，先核对它提供的文件夹、导出或授权接口以及一份实际样本。已有 Markdown 时优先映射到业务库中对应目录。需要转换时先用副本，小批量预览，并保留来源、稳定 ID 和版本。实时同步、权限配置和写回只有在第三方确实提供相应能力并通过测试后才登记为可用。缺少可验证接口时，给出手动导入方式。
