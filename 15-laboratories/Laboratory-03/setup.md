---
title: "Configuração do ambiente"
---

Este guia prepara uma instância local do Paperless-ngx com PostgreSQL e um broker compatível com Redis. Os comandos devem ser executados na raiz do repositório.

## 1. Instalar ou verificar o Docker

Siga a instalação adequada ao seu sistema operacional na [documentação oficial do Docker Engine](https://docs.docker.com/engine/install/). No Docker Desktop, o Engine e o Compose já são fornecidos juntos.

Verifique a instalação e confirme que o daemon está em execução:

```bash
docker --version
docker info
```

No Linux, se houver erro de permissão no socket, revise o procedimento de pós-instalação do Docker. Não aplique mudanças de permissão sem entender o impacto no computador compartilhado.

## 2. Verificar o Docker Compose

Este projeto usa o plugin Compose v2:

```bash
docker compose version
```

O comando deve responder com uma versão. A forma antiga `docker-compose` não é utilizada pelos scripts.

## 3. Configurar o `.env`

A forma recomendada é executar:

```bash
./scripts/setup.sh
```

O script:

1. verifica Docker e Docker Compose;
2. cria as pastas locais necessárias;
3. copia `.env.example` para `.env`, caso ainda não exista;
4. substitui os valores de exemplo da senha do banco e da chave secreta por valores aleatórios;
5. valida o Compose e baixa as imagens.

Se preferir configurar manualmente:

```bash
cp .env.example .env
```

Edite ao menos `PAPERLESS_DBPASS` e `PAPERLESS_SECRET_KEY`. Uma chave pode ser gerada com:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(64))"
```

Confira também a porta, o fuso horário, o idioma de OCR e os valores `USERMAP_UID`/`USERMAP_GID`. Em Linux, os dois últimos podem ser verificados com `id -u` e `id -g`. O arquivo `.env` contém segredos e está ignorado pelo Git; apenas `.env.example` deve ser versionado.

## 4. Iniciar o Paperless-ngx

```bash
./scripts/start.sh
```

O equivalente sem o script é:

```bash
docker compose --env-file .env -f docker/docker-compose.yml up -d
```

Na primeira execução, aguarde a criação e as migrações do banco. Crie então uma conta administrativa de forma interativa:

```bash
docker compose --env-file .env -f docker/docker-compose.yml exec webserver python manage.py createsuperuser
```

Use uma senha exclusiva para o laboratório. Como superusuários têm acesso total, contas comuns devem ser preferidas nos testes cotidianos.

## 5. Acessar pelo navegador

Abra <http://localhost:8000>. Se `PAPERLESS_PORT` tiver sido alterada, use a porta correspondente. Entre com o superusuário criado na etapa anterior.

![Tela de login do Paperless-ngx](/assets/screenshots/laboratorio-3/01-login.png)

*Figura 1 — Tela de autenticação observada no ambiente local.*

Após a autenticação, o dashboard confirma que a aplicação está disponível e
apresenta os documentos que o usuário tem permissão para visualizar.

![Dashboard autenticado do Paperless-ngx](/assets/screenshots/laboratorio-3/02-dashboard.png)

*Figura 2 — Dashboard da PoC com quatro documentos sintéticos.*

## 6. Verificar os containers

```bash
docker compose --env-file .env -f docker/docker-compose.yml ps
```

Os serviços esperados são:

- `webserver`: interface web, consumidor e trabalhadores do Paperless-ngx;
- `db`: PostgreSQL;
- `broker`: broker compatível com Redis para tarefas assíncronas.

O banco e o broker devem aparecer como saudáveis. O webserver deve aparecer em execução e publicar a porta local configurada.

## 7. Visualizar logs

Todos os serviços:

```bash
./scripts/logs.sh
```

Apenas a aplicação ou o banco:

```bash
./scripts/logs.sh webserver
./scripts/logs.sh db
```

Pressione `Ctrl+C` para sair da visualização; isso não encerra os containers.

## 8. Reiniciar ou encerrar o ambiente

Reiniciar:

```bash
docker compose --env-file .env -f docker/docker-compose.yml restart
```

Encerrar sem apagar dados:

```bash
./scripts/stop.sh
```

O comando equivalente é `docker compose --env-file .env -f docker/docker-compose.yml down`. Os volumes nomeados permanecem para a próxima execução. A remoção com `down -v` é destrutiva e não deve ser usada sem backup e intenção explícita de apagar o laboratório.

## Referências oficiais

- [Instalação do Paperless-ngx](https://docs.paperless-ngx.com/setup/)
- [Configuração do Paperless-ngx](https://docs.paperless-ngx.com/configuration/)
- [Administração do Paperless-ngx](https://docs.paperless-ngx.com/administration/)

