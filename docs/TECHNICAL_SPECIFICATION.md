# SAGE MCP Server — Technical Specification
## PRD v1.3 Appendix: JSON Schemas for All Endpoints

---

## Endpoint: `POST /api/v1/memory/search`

### Request Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "required": ["profile_id"],
  "properties": {
    "profile_id": {
      "type": "string",
      "description": "Tenant identifier for RLS isolation",
      "maxLength": 64
    },
    "query": {
      "type": "string",
      "description": "Text query for keyword fallback",
      "maxLength": 4096
    },
    "embedding": {
      "type": "array",
      "description": "384-dimensional float vector for semantic search",
      "items": {"type": "number"},
      "minItems": 384,
      "maxItems": 384
    },
    "top_k": {
      "type": "integer",
      "description": "Number of results to return",
      "minimum": 1,
      "maximum": 50,
      "default": 5
    },
    "filters": {
      "type": "object",
      "description": "Optional key-value filters on metadata/source"
    }
  }
}
```

### Response Schema (200 OK)

```json
{
  "type": "object",
  "required": ["results"],
  "properties": {
    "results": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["fact_id", "text", "score"],
        "properties": {
          "fact_id": {"type": "integer"},
          "text": {"type": "string"},
          "score": {"type": "number", "description": "Cosine distance (lower = closer)"},
          "source": {"type": "string"}
        }
      }
    }
  }
}
```

---

## Endpoint: `POST /api/v1/memory/store`

### Request Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "required": ["profile_id", "type", "content"],
  "properties": {
    "profile_id": {
      "type": "string",
      "maxLength": 64
    },
    "type": {
      "type": "string",
      "enum": ["fact", "node", "edge"],
      "description": "Storage target type"
    },
    "content": {
      "type": "string",
      "maxLength": 65535,
      "description": "Text content or edge evidence"
    },
    "embedding": {
      "type": "array",
      "items": {"type": "number"},
      "minItems": 384,
      "maxItems": 384,
      "description": "Required for fact type"
    },
    "metadata": {
      "type": "object",
      "properties": {
        "source": {"type": "string", "default": "memory"},
        "label": {"type": "string"},
        "kind": {"type": "string", "default": "fact"},
        "model_version": {"type": "string", "default": "sentence-transformers/all-MiniLM-L6-v2"},
        "source_id": {"type": "integer"},
        "target_id": {"type": "integer"},
        "relation": {"type": "string", "default": "related_to"},
        "weight": {"type": "number", "default": 1.0},
        "confidence": {"type": "number", "default": 0.8}
      }
    }
  }
}
```

### Response Schema (200 OK)

```json
{
  "type": "object",
  "required": ["stored_id", "type", "status"],
  "properties": {
    "stored_id": {"type": "integer"},
    "type": {"type": "string", "enum": ["fact", "node", "edge"]},
    "status": {"type": "string", "enum": ["success"]}
  }
}
```

---

## Endpoint: `POST /api/v1/memory/retrieve`

### Request Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "required": ["profile_id"],
  "oneOf": [
    {"required": ["fact_id"]},
    {"required": ["embedding"]}
  ],
  "properties": {
    "profile_id": {"type": "string", "maxLength": 64},
    "fact_id": {"type": "integer"},
    "embedding": {
      "type": "array",
      "items": {"type": "number"},
      "minItems": 384,
      "maxItems": 384
    },
    "top_k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 1}
  }
}
```

### Response Schema (200 OK — by ID)

```json
{
  "type": "object",
  "required": ["fact_id", "text"],
  "properties": {
    "fact_id": {"type": "integer"},
    "text": {"type": "string"},
    "source": {"type": "string"},
    "created_at": {"type": "string", "format": "date-time"}
  }
}
```

### Response Schema (200 OK — by vector)

Same as `/api/v1/memory/search` response.

---

## Endpoint: `GET /api/v1/memory/context`

### Request Parameters (query string)

| Parameter | Type | Required | Default | Description |
|:---|:---|:---|:---|:---|
| `profile_id` | string | yes | — | Tenant identifier |
| `conversation_id` | string | yes | — | Conversation UUID |
| `limit` | integer | no | 50 | Messages to retrieve (max: 200) |

### Response Schema (200 OK)

```json
{
  "type": "object",
  "required": ["conversation_id", "messages"],
  "properties": {
    "conversation_id": {"type": "string"},
    "messages": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["role", "content", "timestamp"],
        "properties": {
          "role": {"type": "string", "enum": ["user", "assistant", "system"]},
          "content": {"type": "string"},
          "timestamp": {"type": "string", "format": "date-time"},
          "tokens": {"type": ["integer", "null"]},
          "model": {"type": ["string", "null"]}
        }
      }
    }
  }
}
```

---

## Endpoint: `POST /api/v1/memory/feedback`

### Request Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "required": ["profile_id", "query"],
  "properties": {
    "profile_id": {"type": "string", "maxLength": 64},
    "query": {"type": "string", "description": "The query that missed the expected fact"},
    "missing_node_id": {"type": ["integer", "null"]},
    "missing_edge_id": {"type": ["integer", "null"]},
    "context": {"type": ["string", "null"]},
    "score_before": {"type": ["number", "null"]}
  }
}
```

### Response Schema (200 OK)

```json
{
  "type": "object",
  "required": ["feedback_id", "status"],
  "properties": {
    "feedback_id": {"type": "integer"},
    "status": {"type": "string", "enum": ["submitted"]}
  }
}
```

---

## Endpoint: `GET /health`

### Response Schema (200 OK)

```json
{
  "type": "object",
  "required": ["status", "timestamp"],
  "properties": {
    "status": {"type": "string", "enum": ["ok"]},
    "timestamp": {"type": "number", "description": "Unix epoch"}
  }
}
```

---

## Error Response Schema (All Endpoints)

### 401 Unauthorized

```json
{
  "type": "object",
  "required": ["error"],
  "properties": {
    "error": {"type": "string", "enum": ["missing_authorization_header", "invalid_api_key"]}
  }
}
```

### 429 Too Many Requests

```json
{
  "type": "object",
  "required": ["error", "limit", "window_seconds", "retry_after"],
  "properties": {
    "error": {"type": "string", "enum": ["rate_limit_exceeded"]},
    "limit": {"type": "integer"},
    "window_seconds": {"type": "integer"},
    "retry_after": {"type": "integer"}
  }
}
```

### 400 Bad Request

```json
{
  "type": "object",
  "required": ["error"],
  "properties": {
    "error": {"type": "string"},
    "expected": {"type": "string"}
  }
}
```

---

## Authentication

All protected endpoints require:
```
Authorization: Bearer <SAGE_API_KEY>
```

The `<SAGE_API_KEY>` is validated via `verify_api_key(profile_id, token)` SECURITY DEFINER function in PostgreSQL. The plaintext key is bcrypt-hashed in `profiles.api_key_hash`.

## Rate Limiting

| Header | Description |
|:---|:---|
| `X-RateLimit-Limit` | Requests per minute allowed |
| `X-RateLimit-Remaining` | Requests remaining in current window |
| `Retry-After` | Seconds until rate limit resets (429 only) |

## License

MIT
