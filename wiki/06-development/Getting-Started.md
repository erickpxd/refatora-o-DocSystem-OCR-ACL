---
title: "Primeiros passos"
---

Tenha Git, Docker Engine em execução, Docker Compose v2 e Make. Clone os três [repositórios de código](/06-development/Repository-Structure) lado a lado. Na raiz do capstone:

```bash
make setup
make up
make createsuperuser
make healthcheck
```

Abra `http://localhost:8000`. Use um PDF sintético para verificar login, upload, estado da tarefa e busca. Para testar OCR remoto ou busca, siga a configuração da stack modernizada.

[Ambiente local](/06-development/Local-Environment)
