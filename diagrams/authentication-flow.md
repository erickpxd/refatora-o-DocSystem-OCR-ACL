# Fluxo de autenticação

```mermaid
flowchart TD
    A[Usuário] --> B[Login]
    B --> C{Validação}
    C -->|Válida| D[Autenticação]
    C -->|Inválida| E[Acesso negado]
    D --> F[Grupos e permissões]
    F --> G{Recurso autorizado?}
    G -->|Sim| H[Acesso ao recurso]
    G -->|Não| E
```

O fluxo separa autenticação de autorização e explicita os dois possíveis pontos de negação.

