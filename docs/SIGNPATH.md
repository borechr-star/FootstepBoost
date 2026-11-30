# SignPath 开源代码签名：申请与配置指南

目标：让 FootstepBoost 的发布附件拿到公共信任链的 Authenticode 签名（SignPath Foundation 证书），构建与签名在 GitHub Actions 里全自动完成，Windows 不再显示「未知发布者」。

条件依据：<https://signpath.org/terms.html>

---

## 一、资格自检（对照 SignPath Foundation 条款）

| 条款 | 本项目状态 |
|---|---|
| 无恶意代码 | 满足：仅系统层音频后处理 |
| OSI 许可证、无商业双许可 | 满足：MIT，`LICENSE` 在仓库根目录 |
| 无专有组件 | 满足：依赖 numpy / scipy / sounddevice（BSD/MIT，属于 System Libraries，允许打包）；图标与代码全部自产 |
| 持续维护 | 满足：仓库活跃维护中 |
| 已发布待签形式 | 满足：v3.4 Release 已发布 |
| 功能有文档 | 满足：README 与发布页完整描述 |
| 全员启用 MFA（GitHub + SignPath） | **待办：需要在 GitHub 账号上开启两步验证** |
| 自动化构建 | 已就绪：`.github/workflows/release-signpath.yml` |
| 首页写明 Code signing policy | 已就绪：README「代码签名政策」章节 |
| 签名文件元数据（产品名/版本） | 已就绪：`assets/version_info.txt` 已接入构建 |
| 非黑客工具 | 满足：不探测/利用漏洞，不绕过执行环境安全机制 |

## 二、提交申请（需要你本人操作）

1. 打开 <https://signpath.org/apply>，按表单填写（答案可直接复制下面英文内容）。
2. 审批通常需要几天；通过后 SignPath Foundation 会提供 SignPath.io 的组织与项目信息。

申请表参考答案（英文）：

```text
Project name: FootstepBoost
Repository URL: https://github.com/borechr-star/FootstepBoost
License: MIT

Description:
FootstepBoost is a Windows system-level, real-time audio post-processor
that enhances footsteps and suppresses gunshots and vehicle noise in PUBG.
It captures the target process's audio stream via WASAPI process loopback,
applies multi-band processing and limiting locally, and plays the result to
the output device. It does not read game memory, inject processes, or modify
game files.

Download page: https://github.com/borechr-star/FootstepBoost/releases/latest

Maintainer statement: I am the owner and maintainer of this repository.
```

## 三、审批通过后：SignPath.io 配置

1. 注册 SignPath.io 账号（<https://app.signpath.io>），**开启 MFA**。
2. 创建 / 进入你的 Organization（使用审批邮件中提供的组织信息）。
3. 添加 Trusted Build System：`GitHub.com`（连接器），并安装 **SignPath GitHub App** 到 `borechr-star/FootstepBoost` 仓库（用于审计日志与来源校验）。
4. 创建 Project：
   - slug 建议：`footstepboost`
   - 关联 GitHub 仓库与上面的 Trusted Build System
5. 创建 Artifact Configuration：
   - 根元素选 **ZIP file**（upload-artifact 默认打包成 zip），内含 `FootstepBoost.exe`（PE file）
   - 开启 File metadata restrictions 并设置：`ProductName = FootstepBoost`、`ProductVersion = 3.4.1.0`（与 `assets/version_info.txt` 保持一致；发新版时两边同步更新）
6. 创建 Signing Policy：
   - slug 必须为 `release-signing`（与工作流一致）
   - 勾选人工批准（Approval）：每个签名请求需 Approver 在 SignPath 里点批准
7. 创建 CI User，生成 API Token。

## 四、把信息填进仓库

1. GitHub 仓库 → Settings → Secrets and variables → Actions → New repository secret：
   - 名称：`SIGNPATH_API_TOKEN`
   - 值：上面生成的 CI User API Token
2. 编辑 `.github/workflows/release-signpath.yml`：
   - `organization-id`: 替换 `REPLACE_ORGANIZATION_ID`（SignPath 组织 ID）
   - `project-slug`: 替换 `REPLACE_PROJECT_SLUG`（如 `footstepboost`）
3. GitHub 仓库 → Settings → Secrets and variables → Actions → Variables → New repository variable：
   - 名称：`SIGNPATH_ENABLED`，值：`true`
   - 工作流以该变量为总开关；配置完成前不会触发半配置的签名任务

## 五、日常发布流程

1. 更新 `app.py` 的版本号、`assets/version_info.txt`（FileVersion/ProductVersion）、SignPath 元数据限制，提交并打 tag：`git tag v3.5 && git push origin v3.5`。
2. tag 推送自动触发 `Build and Sign (SignPath)` 工作流：GitHub 托管 Windows 构建 → 上传工件 → 提交签名请求。
3. 到 SignPath 里批准该签名请求（Approval 步骤）。
4. 工作流下载已签名 exe，计算 SHA256 并自动挂到对应 GitHub Release。

## 六、常见问题

- **MFA**：条款要求所有团队成员在 GitHub 与 SignPath 都开两步验证；不开会被拒。
- **rerun 限制**：带策略的构建最多允许 3 次重跑，重跑超限会失败——失败后推新 tag 重来，不要反复 rerun。
- **必须 GitHub 托管 runner**：OSS 订阅要求签名请求之前的所有 job 都在 GitHub-hosted runner 上执行，本工作流已满足（windows-latest）。
- **ZIP 根元素**：upload-artifact 默认把文件打成 zip，所以 Artifact Configuration 的根元素必须配成 ZIP file；如改用 `compression-level: 0` 上传裸文件，则根元素配 PE file 并给签名步骤加 `skip-decompress: true`。
- **人工批准**：条款要求「每个发布需要签名的人工批准」，Signing Policy 里不要跳过 Approval 步骤。
- **与自签名共存**：SignPath 获批前，本地仍可用 `.\build.ps1 -Sign` 出带项目自签名证书的包；获批后正式发布统一走 CI 签名版。
