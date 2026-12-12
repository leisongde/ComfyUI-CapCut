# Tela H3 runtime

ComfyUI-CapCut 的 Tela H3 适配器源码位于 `api.py`、`web/` 和 `frontend/`。Tela 运行时本身属于独立的第三方软件，当前版本标识为 `0.5.19`。

由于 Windows 运行时包含超过 GitHub 单文件限制的大型 DLL 和可执行文件，仓库只保留版本信息、许可证和第三方声明，不把 Tela 二进制包提交到 Git。需要使用 Tela H3 时，请从你有权使用的 Tela 发行包复制以下结构到本目录：

```text
tela/
└── bin/
    └── tela-v0.5.19/
        ├── bin/tela.exe
        ├── bin/h3.dll
        ├── bin/tela.dll
        ├── bin/cudart64_12.dll
        ├── bin/cublasLt64_12.dll
        └── assets/
```

也可以通过 `CAPCUT_TELA_HOME` 或 `TELA_HOME` 指向包含 `bin/tela.exe` 的 Tela 运行时目录。

模型权重不随本仓库提供。请把兼容的 Tela H3 模型放到 `ComfyUI/models/tela/`，或者设置 `CAPCUT_TELA_MODELS` / `TELA_MODELS` 指向包含 `diffusion_models/`、`loras/` 和 `text_encoders/` 的模型目录。

Tela 的许可全文见 [`TELA-BINARY-LICENSE.txt`](TELA-BINARY-LICENSE.txt)，其第三方组件声明见 [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt)。模型权重、CUDA、FFmpeg 和其他组件仍按各自许可使用。
