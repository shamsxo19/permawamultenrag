
CREATE TABLE tenants (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    password_hash TEXT NOT NULL,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE (tenant_id, email),
    UNIQUE (id, tenant_id)
);

CREATE TABLE roles (
    id SERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),

    UNIQUE (tenant_id, name),
    UNIQUE (id, tenant_id)
);

CREATE TABLE user_roles (
    user_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL,

    PRIMARY KEY (user_id, role_id),

    FOREIGN KEY (user_id, tenant_id)
        REFERENCES users(id, tenant_id),

    FOREIGN KEY (role_id, tenant_id)
        REFERENCES roles(id, tenant_id)
);

CREATE TABLE documents (
    id SERIAL PRIMARY KEY,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    content TEXT NOT NULL,
    embedding vector(384),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    UNIQUE (id, tenant_id)
);

CREATE TABLE document_roles (
    document_id INTEGER NOT NULL,
    role_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL,

    PRIMARY KEY (document_id, role_id),

    FOREIGN KEY (document_id, tenant_id)
        REFERENCES documents(id, tenant_id),

    FOREIGN KEY (role_id, tenant_id)
        REFERENCES roles(id, tenant_id)
);
