---
name: bbsync-course-layout
description: 为指定的一门 Blackboard 课程生成或更新 bbsync 课件归档 TOML，用本地课程目录和在线附件清单校验分类。适用于“给 ECE3200 生成课程配置”一类请求。
---

# 生成单门课程归档配置

## 确认课程与附件

从用户指定的本地课程目录开始，查看子目录及代表性文件。用项目环境下的 `bbsync courses` 找到对应的在读课程。若同一短代码匹配多个学期或班级，用用户给出的学期、班级或完整标识消歧。只有本地目录、无法确认 BB 课程身份时，说明还缺什么信息。

复用 `bbsync.cli._authed()` 的已登录客户端和 `pick_course` 的选课逻辑。只遍历选中的课程，保留每个附件的三个字段，以便判断同名文件和课件用途：

```python
client, _, _ = _authed()
active = [c for c in client.list_courses(client.get_me().id) if c.is_active]
course = pick_course(active, ref)
for ancestors, item in client.walk_contents(course.id):
    if item.handler == "resource/x-bb-folder":
        continue
    for att in client.list_attachments(course.id, item.id):
        print(ancestors, item.title, att.file_name)
```

`course.id` 用于 API 请求，`course.course_id` 用于配置匹配。例如 BB 返回 `ECE401626103864` 时，项目文件名应为 `courses/ECE401626103864.toml`。加载器只支持完整标识或英文冒号前缀，忽略大小写；数字后缀是标识的一部分。若登录或遍历失败，可依据已有材料起草，并标明线上核对范围。

## 编写规则

沿用该课程已有 TOML 和本地目录命名。根据 BB 祖先目录、条目标题和已有文件位置判断用途，再选择能在**附件文件名**中实际命中的子串。例如：

```toml
root = "~/Course/ECE4016"
rules = [
  { filename_contains = "assignment1_details", directory = "Assignments/dnsresolver" },
  { filename_contains = "Assignment", directory = "Assignments" },
]
```

匹配忽略大小写，第一条命中的规则生效。将具体规则放在通用规则前面。`directory` 相对于课程根目录，`"."` 表示根目录。BB 条目标题可帮助识别实验编号，但加载器只检查文件名。若同名附件需要分开存放，检查 BB 祖先目录能否区分，保留原目录或说明限制。没有明确本地归属的资料可沿用 BB 目录。

## 验证与交付

用 `bbsync.config.load_course_layout(Path("courses"), course.course_id)` 读取生成的配置，核对根目录。逐条对在线附件模拟下载器的匹配顺序，查看目标目录是否符合 BB 条目用途；再用现有本地文件抽查，尤其关注多个实验共用的命名、规则重叠和回退目录。校验只需附件元数据。

交付时给出完整课程标识、配置路径、规则命中数与回退数，注明漏查或仍有歧义的条目。需要本机生效时，将这一份已验证的配置同步到 `AppPaths().root / "courses"`（默认 `~/.bbsync/courses/`，支持 `BBSYNC_HOME`），用同一完整标识重新加载并核对内容。
