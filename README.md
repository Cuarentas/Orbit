# Orbit

Windows 代理客户端（UI 优先 · 对标 v2rayN 布局）

## v0.1.0

### 本版改动

1. **托盘图标：**动态**（外圈固定，星与弧线旋转；警告额外闪烁）。
2. **UI 按 v2rayN 风格重排**：顶栏工具条 → 分组/搜索 → 节点表 → 底栏状态 → 日志  
3. **独立日志目录 `logs/`**  
   - `orbit-YYYYMMDD.log`：操作与状态  
   - `core-*.log`：内核完整输出（启动失败时便于排查）

### 体积说明

源码包仅数 MB。完整发布包变大是因为 **Xray/sing-box/mihomo 等核心二进制**，与动态图标无关。

### 运行

```bash
pip install -r requirements.txt
python main.py
```

日志在程序目录下 `logs/` 文件夹。
