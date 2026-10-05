# Fluxo de busca

```mermaid
flowchart TD
    A[Usuário] --> B[Campo de busca]
    B --> C[Consulta]
    C --> D[Índice]
    D --> E[Resultados]
    E --> F[Documento]
```

Resultados e acesso ao documento dependem das permissões do usuário autenticado.

