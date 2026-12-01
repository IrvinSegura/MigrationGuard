-- Schema of the probe demo: what the earlier migrations of the app created.
CREATE TABLE products (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE prices (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint NOT NULL REFERENCES products (id),
    amount_cents integer NOT NULL,
    currency char(3) NOT NULL DEFAULT 'USD',
    fx_rate numeric(10, 4),
    observed_at timestamptz NOT NULL DEFAULT now()
);

-- No foreign key yet: fk-*.sql add it.
CREATE TABLE alerts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    price_id bigint NOT NULL,
    threshold_cents integer NOT NULL
);
