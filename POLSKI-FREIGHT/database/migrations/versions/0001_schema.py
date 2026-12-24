"""schema"""

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")  # equality columns in the dock exclusion constraint
    op.create_table(
        "fee_rules",
        sa.Column(
            "stream",
            sa.Enum(
                "booking_commission",
                "carrier_subscription",
                "shipper_subscription",
                "premium_listing",
                "enterprise_account",
                "fleet_subscription",
                "tracking_service",
                "analytics_subscription",
                "api_access",
                name="revenuestream",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "account_type",
            sa.Enum(
                "standard",
                "premium",
                "enterprise",
                name="accounttype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("category", sa.String(length=32), nullable=True),
        sa.Column("percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("flat_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fee_rules")),
        sa.UniqueConstraint(
            "stream", "account_type", "category", name=op.f("uq_fee_rules_stream_account_type_category")
        ),
    )
    op.create_table(
        "fuel_prices",
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("eur_per_litre", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("valid_on", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fuel_prices")),
        sa.UniqueConstraint("country", "valid_on", name=op.f("uq_fuel_prices_country_valid_on")),
    )
    op.create_table(
        "fx_rates",
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("pln_per_unit", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("valid_on", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_rates")),
        sa.UniqueConstraint("currency", "valid_on", name=op.f("uq_fx_rates_currency_valid_on")),
    )
    op.create_table(
        "market_observations",
        sa.Column("observed_on", sa.Date(), nullable=False),
        sa.Column("origin_name", sa.String(length=160), nullable=False),
        sa.Column("origin_country", sa.String(length=2), nullable=False),
        sa.Column("origin_region", sa.String(length=80), nullable=True),
        sa.Column("destination_name", sa.String(length=160), nullable=False),
        sa.Column("destination_country", sa.String(length=2), nullable=False),
        sa.Column(
            "vehicle_type",
            sa.Enum(
                "curtainsider",
                "refrigerated",
                "flatbed",
                "tanker",
                "box_truck",
                "van",
                "container",
                "specialised",
                name="vehicletype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("distance_km", sa.Numeric(precision=8, scale=1), nullable=False),
        sa.Column("weight_kg", sa.Integer(), nullable=False),
        sa.Column("price_eur", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("empty_km", sa.Numeric(precision=8, scale=1), nullable=False),
        sa.Column("fuel_eur_l", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_observations")),
    )
    op.create_index(
        "ix_market_lane_date",
        "market_observations",
        ["origin_country", "destination_country", "observed_on"],
        unique=False,
    )
    op.create_index(op.f("ix_market_observations_observed_on"), "market_observations", ["observed_on"], unique=False)
    op.create_table(
        "permissions",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_permissions")),
        sa.UniqueConstraint("code", name=op.f("uq_permissions_code")),
    )
    op.create_table(
        "roles",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roles")),
        sa.UniqueConstraint("code", name=op.f("uq_roles_code")),
    )
    op.create_table(
        "tax_rules",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("rate", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("note_pl", sa.String(length=300), nullable=False),
        sa.Column("note_en", sa.String(length=300), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_rules")),
        sa.UniqueConstraint("code", name=op.f("uq_tax_rules_code")),
    )
    op.create_table(
        "users",
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("locale", sa.String(length=5), nullable=False),
        sa.Column("mfa_secret", sa.LargeBinary(), nullable=True),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False),
        sa.Column("mfa_last_step", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "companies",
        sa.Column("legal_name", sa.String(length=200), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "shipper",
                "carrier",
                "forwarder",
                "warehouse",
                "port",
                "rail_operator",
                "platform",
                name="companykind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=False),
        sa.Column("vat_id", sa.String(length=32), nullable=False),
        sa.Column("registration_no", sa.String(length=64), nullable=True),
        sa.Column("time_zone", sa.String(length=64), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "account_type",
            sa.Enum(
                "standard",
                "premium",
                "enterprise",
                name="accounttype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "verification",
            sa.Enum(
                "pending",
                "verified",
                "rejected",
                "suspended",
                name="verification",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.Uuid(), nullable=True),
        sa.Column(
            "location_sharing",
            sa.Enum(
                "none",
                "approximate",
                "exact",
                name="locationsharing",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("gps_retention_days", sa.Integer(), nullable=False),
        sa.Column("document_retention_days", sa.Integer(), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["verified_by"], ["users.id"], name=op.f("fk_companies_verified_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_companies")),
        sa.UniqueConstraint("country", "vat_id", name=op.f("uq_companies_country_vat_id")),
    )
    op.create_index(op.f("ix_companies_legal_name"), "companies", ["legal_name"], unique=False)
    op.create_index(op.f("ix_companies_verification"), "companies", ["verification"], unique=False)
    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("permission_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["permission_id"], ["permissions.id"], name=op.f("fk_role_permissions_permission_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name=op.f("fk_role_permissions_role_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("role_id", "permission_id", name=op.f("pk_role_permissions")),
    )
    op.create_table(
        "audit_logs",
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("company_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("entity", sa.String(length=40), nullable=False),
        sa.Column("entity_id", sa.String(length=40), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ip", sa.String(length=45), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_audit_logs_company_id")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_audit_logs_user_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index("ix_audit_entity", "audit_logs", ["entity", "entity_id"], unique=False)
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"], unique=False)
    op.create_index(op.f("ix_audit_logs_company_id"), "audit_logs", ["company_id"], unique=False)
    op.create_table(
        "carriers",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("licence_no", sa.String(length=64), nullable=False),
        sa.Column("licence_valid_until", sa.Date(), nullable=False),
        sa.Column("insurance_policy_no", sa.String(length=64), nullable=False),
        sa.Column("insurance_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("insurance_currency", sa.String(length=3), nullable=False),
        sa.Column("insurance_valid_until", sa.Date(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_carriers_company_id")),
        sa.PrimaryKeyConstraint("company_id", name=op.f("pk_carriers")),
    )
    op.create_table(
        "company_accounts",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_company_accounts_company_id")),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name=op.f("fk_company_accounts_role_id")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_company_accounts_user_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company_accounts")),
        sa.UniqueConstraint("user_id", "company_id", name=op.f("uq_company_accounts_user_id_company_id")),
    )
    op.create_index(op.f("ix_company_accounts_company_id"), "company_accounts", ["company_id"], unique=False)
    op.create_table(
        "drivers",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("employment", sa.String(length=32), nullable=False),
        sa.Column("employed_since", sa.Date(), nullable=True),
        sa.Column("licence_no", sa.String(length=40), nullable=False),
        sa.Column("licence_categories", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("licence_valid_until", sa.Date(), nullable=False),
        sa.Column("languages", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hourly_cost_eur", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_drivers_company_id")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_drivers_user_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drivers")),
        sa.UniqueConstraint("user_id", name=op.f("uq_drivers_user_id")),
    )
    op.create_index(op.f("ix_drivers_company_id"), "drivers", ["company_id"], unique=False)
    op.create_geospatial_table(
        "locations",
        sa.Column("name_pl", sa.String(length=160), nullable=False),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("region", sa.String(length=80), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "city",
                "site",
                "port",
                "rail_terminal",
                "distribution_centre",
                "border_crossing",
                name="locationkind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column(
            "point",
            Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("time_zone", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_locations_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_locations")),
    )
    op.create_geospatial_index(
        "idx_locations_point", "locations", ["point"], unique=False, postgresql_using="gist", postgresql_ops={}
    )
    op.create_index(op.f("ix_locations_company_id"), "locations", ["company_id"], unique=False)
    op.create_index(op.f("ix_locations_country"), "locations", ["country"], unique=False)
    op.create_index(op.f("ix_locations_name_en"), "locations", ["name_en"], unique=False)
    op.create_index(op.f("ix_locations_name_pl"), "locations", ["name_pl"], unique=False)
    op.create_table(
        "matching_rules",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column(
            "side",
            sa.Enum("shipper", "carrier", name="party", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column(
            "mode",
            sa.Enum(
                "manual",
                "auto_propose",
                "auto_contract",
                name="matchmode",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("min_score", sa.Integer(), nullable=False),
        sa.Column("max_empty_km", sa.Integer(), nullable=False),
        sa.Column("rate_limit_eur_km", sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column("granted_by", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_matching_rules_company_id")),
        sa.ForeignKeyConstraint(["granted_by"], ["users.id"], name=op.f("fk_matching_rules_granted_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_matching_rules")),
        sa.UniqueConstraint("company_id", "side", name=op.f("uq_matching_rules_company_id_side")),
    )
    op.create_table(
        "notifications",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_notifications_company_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(op.f("ix_notifications_company_id"), "notifications", ["company_id"], unique=False)
    op.create_index(
        "ix_notifications_unsent",
        "notifications",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("sent_at IS NULL"),
    )
    op.create_table(
        "rate_cards",
        sa.Column("shipper_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=False),
        sa.Column("origin_country", sa.String(length=2), nullable=False),
        sa.Column("destination_country", sa.String(length=2), nullable=False),
        sa.Column(
            "vehicle_type",
            sa.Enum(
                "curtainsider",
                "refrigerated",
                "flatbed",
                "tanker",
                "box_truck",
                "van",
                "container",
                "specialised",
                name="vehicletype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("rate_per_km", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column("minimum_charge", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["carrier_id"], ["companies.id"], name=op.f("fk_rate_cards_carrier_id")),
        sa.ForeignKeyConstraint(["shipper_id"], ["companies.id"], name=op.f("fk_rate_cards_shipper_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rate_cards")),
    )
    op.create_index(op.f("ix_rate_cards_carrier_id"), "rate_cards", ["carrier_id"], unique=False)
    op.create_index(op.f("ix_rate_cards_shipper_id"), "rate_cards", ["shipper_id"], unique=False)
    op.create_table(
        "refresh_tokens",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_refresh_tokens_company_id")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_refresh_tokens_user_id"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(op.f("ix_refresh_tokens_family_id"), "refresh_tokens", ["family_id"], unique=False)
    op.create_index(op.f("ix_refresh_tokens_user_id"), "refresh_tokens", ["user_id"], unique=False)
    op.create_table(
        "shippers",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("credit_limit", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("credit_currency", sa.String(length=3), nullable=False),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_shippers_company_id")),
        sa.PrimaryKeyConstraint("company_id", name=op.f("pk_shippers")),
    )
    op.create_geospatial_table(
        "vehicles",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("registration", sa.String(length=20), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("vin", sa.String(length=17), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "curtainsider",
                "refrigerated",
                "flatbed",
                "tanker",
                "box_truck",
                "van",
                "container",
                "specialised",
                name="vehicletype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("manufacturer", sa.String(length=60), nullable=False),
        sa.Column("model", sa.String(length=60), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("capacity_kg", sa.Integer(), nullable=False),
        sa.Column("volume_m3", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("pallet_places", sa.Integer(), nullable=False),
        sa.Column("gross_weight_t", sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column("height_m", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column("euro_class", sa.Integer(), nullable=False),
        sa.Column(
            "fuel",
            sa.Enum(
                "diesel",
                "lng",
                "cng",
                "electric",
                "hvo",
                name="fueltype",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("consumption_l_100km", sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column("mileage_km", sa.Integer(), nullable=False),
        sa.Column("running_cost_eur_km", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("equipment", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("temp_min_c", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("temp_max_c", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("insurance_policy", sa.String(length=64), nullable=False),
        sa.Column("insurance_valid_until", sa.Date(), nullable=False),
        sa.Column("inspection_valid_until", sa.Date(), nullable=False),
        sa.Column("gps_device_ref", sa.String(length=64), nullable=True),
        sa.Column("driver_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "available",
                "in_transit",
                "maintenance",
                "inactive",
                name="vehiclestatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "last_point",
            Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
            ),
            nullable=True,
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_vehicles_company_id")),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], name=op.f("fk_vehicles_driver_id"), use_alter=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vehicles")),
        sa.UniqueConstraint("country", "registration", name=op.f("uq_vehicles_country_registration")),
        sa.UniqueConstraint("gps_device_ref", name=op.f("uq_vehicles_gps_device_ref")),
        sa.UniqueConstraint("vin", name=op.f("uq_vehicles_vin")),
    )
    op.create_geospatial_index(
        "idx_vehicles_last_point", "vehicles", ["last_point"], unique=False, postgresql_using="gist", postgresql_ops={}
    )
    op.create_index(op.f("ix_vehicles_company_id"), "vehicles", ["company_id"], unique=False)
    op.create_index(op.f("ix_vehicles_status"), "vehicles", ["status"], unique=False)
    op.create_index(op.f("ix_vehicles_type"), "vehicles", ["type"], unique=False)
    op.create_table(
        "cargo_listings",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("origin_id", sa.Uuid(), nullable=False),
        sa.Column("destination_id", sa.Uuid(), nullable=False),
        sa.Column("collect_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deliver_by", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("weight_kg", sa.Integer(), nullable=False),
        sa.Column("volume_m3", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("pallets", sa.Integer(), nullable=False),
        sa.Column("loading_requirements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unloading_requirements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("vehicle_types", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("equipment", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("temp_min_c", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("temp_max_c", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("adr_class", sa.String(length=8), nullable=True),
        sa.Column(
            "pricing_model",
            sa.Enum(
                "fixed",
                "per_km",
                "per_tonne",
                "per_pallet",
                "per_cbm",
                "contract",
                "spot",
                "negotiated",
                name="pricingmodel",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("price", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("unit_rate", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("distance_km", sa.Numeric(precision=8, scale=1), nullable=True),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("instant_booking", sa.Boolean(), nullable=False),
        sa.Column("premium", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "open",
                "awarded",
                "withdrawn",
                "expired",
                name="listingstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("deliver_by > collect_at", name=op.f("ck_cargo_listings_deadline_after_collection")),
        sa.CheckConstraint("weight_kg > 0", name=op.f("ck_cargo_listings_weight_positive")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_cargo_listings_company_id")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_cargo_listings_created_by")),
        sa.ForeignKeyConstraint(["destination_id"], ["locations.id"], name=op.f("fk_cargo_listings_destination_id")),
        sa.ForeignKeyConstraint(["origin_id"], ["locations.id"], name=op.f("fk_cargo_listings_origin_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cargo_listings")),
        sa.UniqueConstraint("reference", name=op.f("uq_cargo_listings_reference")),
    )
    op.create_index(op.f("ix_cargo_listings_company_id"), "cargo_listings", ["company_id"], unique=False)
    op.create_index(op.f("ix_cargo_listings_destination_id"), "cargo_listings", ["destination_id"], unique=False)
    op.create_index(op.f("ix_cargo_listings_origin_id"), "cargo_listings", ["origin_id"], unique=False)
    op.create_index(op.f("ix_cargo_listings_status"), "cargo_listings", ["status"], unique=False)
    op.create_index(
        "ix_cargo_open_collect",
        "cargo_listings",
        ["collect_at"],
        unique=False,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_table(
        "driver_documents",
        sa.Column("driver_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["driver_id"], ["drivers.id"], name=op.f("fk_driver_documents_driver_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_driver_documents")),
    )
    op.create_index(op.f("ix_driver_documents_driver_id"), "driver_documents", ["driver_id"], unique=False)
    op.create_table(
        "duty_records",
        sa.Column("driver_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "driving",
                "other_work",
                "availability",
                "rest",
                name="dutykind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=300), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("ends_at > starts_at", name=op.f("ck_duty_records_period")),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], name=op.f("fk_duty_records_driver_id")),
        sa.ForeignKeyConstraint(["recorded_by"], ["users.id"], name=op.f("fk_duty_records_recorded_by")),
        sa.ForeignKeyConstraint(["supersedes_id"], ["duty_records.id"], name=op.f("fk_duty_records_supersedes_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_duty_records")),
        sa.UniqueConstraint("supersedes_id", name=op.f("uq_duty_records_supersedes_id")),
    )
    op.create_index(op.f("ix_duty_records_driver_id"), "duty_records", ["driver_id"], unique=False)
    op.create_table(
        "maintenance_records",
        sa.Column("vehicle_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=80), nullable=False),
        sa.Column("scheduled_on", sa.Date(), nullable=False),
        sa.Column("completed_on", sa.Date(), nullable=True),
        sa.Column("mileage_km", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_maintenance_records_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_maintenance_records")),
    )
    op.create_index(op.f("ix_maintenance_records_vehicle_id"), "maintenance_records", ["vehicle_id"], unique=False)
    op.create_table(
        "vehicle_availability",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("vehicle_id", sa.Uuid(), nullable=False),
        sa.Column("current_location_id", sa.Uuid(), nullable=False),
        sa.Column("next_location_id", sa.Uuid(), nullable=True),
        sa.Column("destination_id", sa.Uuid(), nullable=True),
        sa.Column("available_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_weight_kg", sa.Integer(), nullable=False),
        sa.Column("available_volume_m3", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("preferred_countries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rate_per_km", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column("minimum_charge", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("premium", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "open",
                "awarded",
                "withdrawn",
                "expired",
                name="listingstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("available_weight_kg > 0", name=op.f("ck_vehicle_availability_weight_positive")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_vehicle_availability_company_id")),
        sa.ForeignKeyConstraint(
            ["current_location_id"], ["locations.id"], name=op.f("fk_vehicle_availability_current_location_id")
        ),
        sa.ForeignKeyConstraint(
            ["destination_id"], ["locations.id"], name=op.f("fk_vehicle_availability_destination_id")
        ),
        sa.ForeignKeyConstraint(
            ["next_location_id"], ["locations.id"], name=op.f("fk_vehicle_availability_next_location_id")
        ),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_vehicle_availability_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vehicle_availability")),
        sa.UniqueConstraint("reference", name=op.f("uq_vehicle_availability_reference")),
    )
    op.create_index(
        "ix_availability_open_from",
        "vehicle_availability",
        ["available_from"],
        unique=False,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(op.f("ix_vehicle_availability_company_id"), "vehicle_availability", ["company_id"], unique=False)
    op.create_index(op.f("ix_vehicle_availability_status"), "vehicle_availability", ["status"], unique=False)
    op.create_index(op.f("ix_vehicle_availability_vehicle_id"), "vehicle_availability", ["vehicle_id"], unique=False)
    op.create_table(
        "warehouses",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("pallet_capacity", sa.Integer(), nullable=False),
        sa.Column("docks", sa.Integer(), nullable=False),
        sa.Column("temperature_controlled", sa.Boolean(), nullable=False),
        sa.Column("customs_warehouse", sa.Boolean(), nullable=False),
        sa.Column("storage_rate_pallet_day", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_warehouses_company_id")),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"], name=op.f("fk_warehouses_location_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouses")),
    )
    op.create_index(op.f("ix_warehouses_company_id"), "warehouses", ["company_id"], unique=False)
    op.create_table(
        "freight_offers",
        sa.Column("listing_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=False),
        sa.Column("vehicle_id", sa.Uuid(), nullable=True),
        sa.Column(
            "pricing_model",
            sa.Enum(
                "fixed",
                "per_km",
                "per_tonne",
                "per_pallet",
                "per_cbm",
                "contract",
                "spot",
                "negotiated",
                name="pricingmodel",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("unit_rate", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("collect_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deliver_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("conditions", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "submitted",
                "countered",
                "accepted",
                "rejected",
                "withdrawn",
                "expired",
                name="offerstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "proposed_by",
            sa.Enum("shipper", "carrier", name="party", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("carrier_user_id", sa.Uuid(), nullable=True),
        sa.Column("shipper_user_id", sa.Uuid(), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("price > 0", name=op.f("ck_freight_offers_price_positive")),
        sa.ForeignKeyConstraint(["carrier_id"], ["companies.id"], name=op.f("fk_freight_offers_carrier_id")),
        sa.ForeignKeyConstraint(["carrier_user_id"], ["users.id"], name=op.f("fk_freight_offers_carrier_user_id")),
        sa.ForeignKeyConstraint(["listing_id"], ["cargo_listings.id"], name=op.f("fk_freight_offers_listing_id")),
        sa.ForeignKeyConstraint(["shipper_user_id"], ["users.id"], name=op.f("fk_freight_offers_shipper_user_id")),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_freight_offers_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_freight_offers")),
    )
    op.create_index(op.f("ix_freight_offers_carrier_id"), "freight_offers", ["carrier_id"], unique=False)
    op.create_index(op.f("ix_freight_offers_listing_id"), "freight_offers", ["listing_id"], unique=False)
    op.create_index(op.f("ix_freight_offers_status"), "freight_offers", ["status"], unique=False)
    op.create_index(
        "uq_one_active_offer",
        "freight_offers",
        ["listing_id", "carrier_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('submitted','countered')"),
    )
    op.create_table(
        "match_proposals",
        sa.Column("listing_id", sa.Uuid(), nullable=False),
        sa.Column("availability_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("explanation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "contracted",
                "declined",
                "expired",
                name="proposalstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("shipper_approved_by", sa.Uuid(), nullable=True),
        sa.Column("shipper_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("carrier_approved_by", sa.Uuid(), nullable=True),
        sa.Column("carrier_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("by_standing_rule", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["availability_id"], ["vehicle_availability.id"], name=op.f("fk_match_proposals_availability_id")
        ),
        sa.ForeignKeyConstraint(
            ["carrier_approved_by"], ["users.id"], name=op.f("fk_match_proposals_carrier_approved_by")
        ),
        sa.ForeignKeyConstraint(["listing_id"], ["cargo_listings.id"], name=op.f("fk_match_proposals_listing_id")),
        sa.ForeignKeyConstraint(
            ["shipper_approved_by"], ["users.id"], name=op.f("fk_match_proposals_shipper_approved_by")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_match_proposals")),
        sa.UniqueConstraint(
            "listing_id", "availability_id", name=op.f("uq_match_proposals_listing_id_availability_id")
        ),
    )
    op.create_table(
        "freight_contracts",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("listing_id", sa.Uuid(), nullable=False),
        sa.Column("offer_id", sa.Uuid(), nullable=True),
        sa.Column("shipper_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=False),
        sa.Column("price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "pricing_model",
            sa.Enum(
                "fixed",
                "per_km",
                "per_tonne",
                "per_pallet",
                "per_cbm",
                "contract",
                "spot",
                "negotiated",
                name="pricingmodel",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False),
        sa.Column("terms", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("carrier_authorised_by", sa.Uuid(), nullable=False),
        sa.Column("carrier_authorised_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("shipper_authorised_by", sa.Uuid(), nullable=False),
        sa.Column("shipper_authorised_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("basis", sa.String(length=32), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["carrier_authorised_by"], ["users.id"], name=op.f("fk_freight_contracts_carrier_authorised_by")
        ),
        sa.ForeignKeyConstraint(["carrier_id"], ["companies.id"], name=op.f("fk_freight_contracts_carrier_id")),
        sa.ForeignKeyConstraint(["listing_id"], ["cargo_listings.id"], name=op.f("fk_freight_contracts_listing_id")),
        sa.ForeignKeyConstraint(["offer_id"], ["freight_offers.id"], name=op.f("fk_freight_contracts_offer_id")),
        sa.ForeignKeyConstraint(
            ["shipper_authorised_by"], ["users.id"], name=op.f("fk_freight_contracts_shipper_authorised_by")
        ),
        sa.ForeignKeyConstraint(["shipper_id"], ["companies.id"], name=op.f("fk_freight_contracts_shipper_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_freight_contracts")),
        sa.UniqueConstraint("listing_id", name=op.f("uq_freight_contracts_listing_id")),
        sa.UniqueConstraint("reference", name=op.f("uq_freight_contracts_reference")),
    )
    op.create_index(op.f("ix_freight_contracts_carrier_id"), "freight_contracts", ["carrier_id"], unique=False)
    op.create_index(op.f("ix_freight_contracts_shipper_id"), "freight_contracts", ["shipper_id"], unique=False)
    op.create_table(
        "offer_events",
        sa.Column("offer_id", sa.Uuid(), nullable=False),
        sa.Column("actor_company_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("terms", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["actor_company_id"], ["companies.id"], name=op.f("fk_offer_events_actor_company_id")),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name=op.f("fk_offer_events_actor_user_id")),
        sa.ForeignKeyConstraint(["offer_id"], ["freight_offers.id"], name=op.f("fk_offer_events_offer_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offer_events")),
    )
    op.create_index(op.f("ix_offer_events_offer_id"), "offer_events", ["offer_id"], unique=False)
    op.create_table(
        "freight_orders",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("shipper_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=False),
        sa.Column("agreed_terms", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["carrier_id"], ["companies.id"], name=op.f("fk_freight_orders_carrier_id")),
        sa.ForeignKeyConstraint(["contract_id"], ["freight_contracts.id"], name=op.f("fk_freight_orders_contract_id")),
        sa.ForeignKeyConstraint(["shipper_id"], ["companies.id"], name=op.f("fk_freight_orders_shipper_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_freight_orders")),
        sa.UniqueConstraint("contract_id", name=op.f("uq_freight_orders_contract_id")),
        sa.UniqueConstraint("reference", name=op.f("uq_freight_orders_reference")),
    )
    op.create_index(op.f("ix_freight_orders_carrier_id"), "freight_orders", ["carrier_id"], unique=False)
    op.create_index(op.f("ix_freight_orders_shipper_id"), "freight_orders", ["shipper_id"], unique=False)
    op.create_table(
        "marketplace_fees",
        sa.Column(
            "stream",
            sa.Enum(
                "booking_commission",
                "carrier_subscription",
                "shipper_subscription",
                "premium_listing",
                "enterprise_account",
                "fleet_subscription",
                "tracking_service",
                "analytics_subscription",
                "api_access",
                name="revenuestream",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=True),
        sa.Column("base_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("percent", sa.Numeric(precision=6, scale=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("earned_on", sa.Date(), nullable=True),
        sa.Column("reversed", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_marketplace_fees_company_id")),
        sa.ForeignKeyConstraint(
            ["contract_id"], ["freight_contracts.id"], name=op.f("fk_marketplace_fees_contract_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_marketplace_fees")),
        sa.UniqueConstraint("contract_id", name=op.f("uq_marketplace_fees_contract_id")),
    )
    op.create_index(op.f("ix_marketplace_fees_company_id"), "marketplace_fees", ["company_id"], unique=False)
    op.create_index(op.f("ix_marketplace_fees_stream"), "marketplace_fees", ["stream"], unique=False)
    op.create_table(
        "shipments",
        sa.Column("reference", sa.String(length=24), nullable=False),
        sa.Column("listing_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("carrier_id", sa.Uuid(), nullable=True),
        sa.Column("vehicle_id", sa.Uuid(), nullable=True),
        sa.Column("driver_id", sa.Uuid(), nullable=True),
        sa.Column("scheduled_collection", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_delivery", sa.DateTime(timezone=True), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "new_order",
                "awaiting_quotation",
                "quotation_received",
                "contract_accepted",
                "awaiting_collection",
                "collected",
                "in_transit",
                "at_border",
                "at_destination",
                "delivered",
                "awaiting_documentation",
                "completed",
                "disputed",
                "cancelled",
                name="shipmentstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("status_before_dispute", sa.String(length=32), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('new_order','awaiting_quotation','quotation_received','cancelled') OR contract_id IS NOT NULL",
            name=op.f("ck_shipments_contract_before_transport"),
        ),
        sa.CheckConstraint(
            "vehicle_id IS NULL OR contract_id IS NOT NULL", name=op.f("ck_shipments_contract_before_vehicle")
        ),
        sa.ForeignKeyConstraint(["carrier_id"], ["companies.id"], name=op.f("fk_shipments_carrier_id")),
        sa.ForeignKeyConstraint(["contract_id"], ["freight_contracts.id"], name=op.f("fk_shipments_contract_id")),
        sa.ForeignKeyConstraint(["customer_id"], ["companies.id"], name=op.f("fk_shipments_customer_id")),
        sa.ForeignKeyConstraint(["driver_id"], ["drivers.id"], name=op.f("fk_shipments_driver_id")),
        sa.ForeignKeyConstraint(["listing_id"], ["cargo_listings.id"], name=op.f("fk_shipments_listing_id")),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_shipments_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipments")),
        sa.UniqueConstraint("contract_id", name=op.f("uq_shipments_contract_id")),
        sa.UniqueConstraint("listing_id", name=op.f("uq_shipments_listing_id")),
        sa.UniqueConstraint("reference", name=op.f("uq_shipments_reference")),
    )
    op.create_index(op.f("ix_shipments_carrier_id"), "shipments", ["carrier_id"], unique=False)
    op.create_index(op.f("ix_shipments_customer_id"), "shipments", ["customer_id"], unique=False)
    op.create_index(op.f("ix_shipments_driver_id"), "shipments", ["driver_id"], unique=False)
    op.create_index(op.f("ix_shipments_status"), "shipments", ["status"], unique=False)
    op.create_index(op.f("ix_shipments_vehicle_id"), "shipments", ["vehicle_id"], unique=False)
    op.create_table(
        "carrier_ratings",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("reliability", sa.Integer(), nullable=False),
        sa.Column("punctuality", sa.Integer(), nullable=False),
        sa.Column("communication", sa.Integer(), nullable=False),
        sa.Column("documentation", sa.Integer(), nullable=False),
        sa.Column("payment", sa.Integer(), nullable=True),
        sa.Column("damage_reported", sa.Boolean(), nullable=False),
        sa.Column("comment", sa.String(length=1000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["reviewer_id"], ["companies.id"], name=op.f("fk_carrier_ratings_reviewer_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_carrier_ratings_shipment_id")),
        sa.ForeignKeyConstraint(["subject_id"], ["companies.id"], name=op.f("fk_carrier_ratings_subject_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_carrier_ratings")),
        sa.UniqueConstraint("shipment_id", "reviewer_id", name=op.f("uq_carrier_ratings_shipment_id_reviewer_id")),
    )
    op.create_index(op.f("ix_carrier_ratings_subject_id"), "carrier_ratings", ["subject_id"], unique=False)
    op.create_table(
        "customs_records",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("procedure", sa.String(length=16), nullable=False),
        sa.Column("broker_id", sa.Uuid(), nullable=True),
        sa.Column("broker_name", sa.String(length=160), nullable=True),
        sa.Column("hs_code", sa.String(length=12), nullable=True),
        sa.Column("goods_value", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("office_of_departure", sa.String(length=16), nullable=True),
        sa.Column("office_of_destination", sa.String(length=16), nullable=True),
        sa.Column("mrn", sa.String(length=18), nullable=True),
        sa.Column("simulated_ref", sa.String(length=40), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "draft",
                "ready",
                "submitted_simulated",
                "submitted",
                "released",
                name="customsstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["broker_id"], ["companies.id"], name=op.f("fk_customs_records_broker_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_customs_records_shipment_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customs_records")),
    )
    op.create_index(op.f("ix_customs_records_shipment_id"), "customs_records", ["shipment_id"], unique=False)
    op.create_table(
        "disputes",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("opened_by_company", sa.Uuid(), nullable=False),
        sa.Column("opened_by_user", sa.Uuid(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("claimed_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "under_review",
                "resolved",
                name="disputestatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["opened_by_company"], ["companies.id"], name=op.f("fk_disputes_opened_by_company")),
        sa.ForeignKeyConstraint(["opened_by_user"], ["users.id"], name=op.f("fk_disputes_opened_by_user")),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], name=op.f("fk_disputes_resolved_by")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_disputes_shipment_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_disputes")),
    )
    op.create_index(op.f("ix_disputes_shipment_id"), "disputes", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_disputes_status"), "disputes", ["status"], unique=False)
    op.create_table(
        "expenses",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("vehicle_id", sa.Uuid(), nullable=True),
        sa.Column(
            "category",
            sa.Enum(
                "carrier_payment",
                "fuel",
                "toll",
                "driver",
                "vehicle",
                "insurance",
                "warehouse",
                "loading",
                "unloading",
                "customs",
                "administration",
                "other",
                name="expensecategory",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("incurred_on", sa.Date(), nullable=False),
        sa.Column("litres", sa.Numeric(precision=8, scale=1), nullable=True),
        sa.Column("description", sa.String(length=300), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_expenses_company_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_expenses_shipment_id")),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_expenses_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expenses")),
    )
    op.create_index(op.f("ix_expenses_company_id"), "expenses", ["company_id"], unique=False)
    op.create_index(op.f("ix_expenses_incurred_on"), "expenses", ["incurred_on"], unique=False)
    op.create_index(op.f("ix_expenses_shipment_id"), "expenses", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_expenses_vehicle_id"), "expenses", ["vehicle_id"], unique=False)
    op.create_geospatial_table(
        "gps_positions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("vehicle_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column(
            "point",
            Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("heading", sa.Integer(), nullable=True),
        sa.Column("speed_kmh", sa.Integer(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_gps_positions_shipment_id")),
        sa.ForeignKeyConstraint(["vehicle_id"], ["vehicles.id"], name=op.f("fk_gps_positions_vehicle_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gps_positions")),
        sa.UniqueConstraint("vehicle_id", "recorded_at", name=op.f("uq_gps_positions_vehicle_id_recorded_at")),
    )
    op.create_geospatial_index(
        "idx_gps_positions_point", "gps_positions", ["point"], unique=False, postgresql_using="gist", postgresql_ops={}
    )
    op.create_index("ix_gps_shipment_time", "gps_positions", ["shipment_id", "recorded_at"], unique=False)
    op.create_index("ix_gps_vehicle_time", "gps_positions", ["vehicle_id", "recorded_at"], unique=False)
    op.create_table(
        "invoices",
        sa.Column("number", sa.String(length=40), nullable=False),
        sa.Column("issuer_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("net", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("vat", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("gross", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("paid", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_code", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "issued",
                "partially_paid",
                "paid",
                "cancelled",
                name="invoicestatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("factoring_ref", sa.String(length=64), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("paid >= 0 AND paid <= gross", name=op.f("ck_invoices_paid_within_gross")),
        sa.ForeignKeyConstraint(["issuer_id"], ["companies.id"], name=op.f("fk_invoices_issuer_id")),
        sa.ForeignKeyConstraint(["recipient_id"], ["companies.id"], name=op.f("fk_invoices_recipient_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_invoices_shipment_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
        sa.UniqueConstraint("issuer_id", "number", name=op.f("uq_invoices_issuer_id_number")),
    )
    op.create_index(op.f("ix_invoices_due_on"), "invoices", ["due_on"], unique=False)
    op.create_index(op.f("ix_invoices_issuer_id"), "invoices", ["issuer_id"], unique=False)
    op.create_index(op.f("ix_invoices_recipient_id"), "invoices", ["recipient_id"], unique=False)
    op.create_index(op.f("ix_invoices_shipment_id"), "invoices", ["shipment_id"], unique=False)
    op.create_index(op.f("ix_invoices_status"), "invoices", ["status"], unique=False)
    op.create_index(
        "uq_invoice_shipment_pair",
        "invoices",
        ["shipment_id", "issuer_id", "recipient_id"],
        unique=True,
        postgresql_where=sa.text("shipment_id IS NOT NULL AND status <> 'cancelled'"),
    )
    op.create_geospatial_table(
        "routes",
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("objective", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("distance_km", sa.Numeric(precision=8, scale=1), nullable=False),
        sa.Column("driving_minutes", sa.Integer(), nullable=False),
        sa.Column("total_minutes", sa.Integer(), nullable=False),
        sa.Column("toll_eur", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "path",
            Geography(
                geometry_type="LINESTRING",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_routes_company_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_routes_shipment_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_routes")),
        sa.UniqueConstraint("shipment_id", name=op.f("uq_routes_shipment_id")),
    )
    op.create_geospatial_index(
        "idx_routes_path", "routes", ["path"], unique=False, postgresql_using="gist", postgresql_ops={}
    )
    op.create_index(op.f("ix_routes_company_id"), "routes", ["company_id"], unique=False)
    op.create_table(
        "shipment_events",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_company_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_company_id"], ["companies.id"], name=op.f("fk_shipment_events_actor_company_id")
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name=op.f("fk_shipment_events_actor_user_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_shipment_events_shipment_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_events")),
    )
    op.create_index(op.f("ix_shipment_events_shipment_id"), "shipment_events", ["shipment_id"], unique=False)
    op.create_table(
        "stock_units",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("pallets", sa.Integer(), nullable=False),
        sa.Column("weight_kg", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "expected",
                "stored",
                "cross_dock",
                "dispatched",
                name="stockstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("inbound_shipment_id", sa.Uuid(), nullable=True),
        sa.Column("outbound_shipment_id", sa.Uuid(), nullable=True),
        sa.Column("consolidation_code", sa.String(length=32), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["inbound_shipment_id"], ["shipments.id"], name=op.f("fk_stock_units_inbound_shipment_id")
        ),
        sa.ForeignKeyConstraint(
            ["outbound_shipment_id"], ["shipments.id"], name=op.f("fk_stock_units_outbound_shipment_id")
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["companies.id"], name=op.f("fk_stock_units_owner_id")),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], name=op.f("fk_stock_units_warehouse_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_units")),
        sa.UniqueConstraint("code", name=op.f("uq_stock_units_code")),
    )
    op.create_index(op.f("ix_stock_units_consolidation_code"), "stock_units", ["consolidation_code"], unique=False)
    op.create_index(op.f("ix_stock_units_owner_id"), "stock_units", ["owner_id"], unique=False)
    op.create_index(op.f("ix_stock_units_warehouse_id"), "stock_units", ["warehouse_id"], unique=False)
    op.create_table(
        "transport_documents",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "cmr",
                "ecmr",
                "pod",
                "commercial_invoice",
                "packing_list",
                "certificate_of_origin",
                "export_declaration",
                "import_declaration",
                "transit_declaration",
                "adr_document",
                "insurance",
                "carrier_invoice",
                "evidence",
                "other",
                name="documentkind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("filename", sa.String(length=200), nullable=False),
        sa.Column("media_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=80), nullable=False),
        sa.Column("generated_draft", sa.Boolean(), nullable=False),
        sa.Column("retain_until", sa.Date(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_transport_documents_company_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_transport_documents_shipment_id")),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"], name=op.f("fk_transport_documents_uploaded_by")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transport_documents")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_transport_documents_storage_key")),
    )
    op.create_index(op.f("ix_transport_documents_shipment_id"), "transport_documents", ["shipment_id"], unique=False)
    op.create_table(
        "warehouse_bookings",
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column(
            "direction",
            sa.Enum(
                "inbound", "outbound", name="bookingdirection", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("dock", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pallets", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "planned",
                "arrived",
                "completed",
                "cancelled",
                name="bookingstatus",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("warehouse_id"), "="),
            (sa.column("dock"), "="),
            (sa.text("tstzrange(starts_at, ends_at)"), "&&"),
            where=sa.text("status <> 'cancelled'"),
            using="gist",
            name="ex_dock_overlap",
        ),
        sa.CheckConstraint("ends_at > starts_at", name=op.f("ck_warehouse_bookings_period")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_warehouse_bookings_company_id")),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"], name=op.f("fk_warehouse_bookings_shipment_id")),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], name=op.f("fk_warehouse_bookings_warehouse_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_warehouse_bookings")),
    )
    op.create_index(op.f("ix_warehouse_bookings_company_id"), "warehouse_bookings", ["company_id"], unique=False)
    op.create_index(op.f("ix_warehouse_bookings_warehouse_id"), "warehouse_bookings", ["warehouse_id"], unique=False)
    op.create_table(
        "dispute_evidence",
        sa.Column("dispute_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_dispute_evidence_company_id")),
        sa.ForeignKeyConstraint(["dispute_id"], ["disputes.id"], name=op.f("fk_dispute_evidence_dispute_id")),
        sa.ForeignKeyConstraint(
            ["document_id"], ["transport_documents.id"], name=op.f("fk_dispute_evidence_document_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dispute_evidence")),
    )
    op.create_index(op.f("ix_dispute_evidence_dispute_id"), "dispute_evidence", ["dispute_id"], unique=False)
    op.create_table(
        "invoice_lines",
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("net", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("vat_rate", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("vat", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["invoice_id"], ["invoices.id"], name=op.f("fk_invoice_lines_invoice_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_lines")),
    )
    op.create_index(op.f("ix_invoice_lines_invoice_id"), "invoice_lines", ["invoice_id"], unique=False)
    op.create_table(
        "payments",
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("external_ref", sa.String(length=80), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column(
            "status",
            sa.Enum("unmatched", "matched", name="paymentstatus", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payments_positive")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_payments_company_id")),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"], name=op.f("fk_payments_invoice_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("company_id", "external_ref", name=op.f("uq_payments_company_id_external_ref")),
    )
    op.create_index(op.f("ix_payments_company_id"), "payments", ["company_id"], unique=False)
    op.create_index(op.f("ix_payments_invoice_id"), "payments", ["invoice_id"], unique=False)
    op.create_geospatial_table(
        "route_stops",
        sa.Column("route_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column(
            "point",
            Geography(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
                nullable=False,
            ),
            nullable=False,
        ),
        sa.Column("arrive_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["route_id"], ["routes.id"], name=op.f("fk_route_stops_route_id"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_route_stops")),
        sa.UniqueConstraint("route_id", "position", name=op.f("uq_route_stops_route_id_position")),
    )
    op.create_geospatial_index(
        "idx_route_stops_point", "route_stops", ["point"], unique=False, postgresql_using="gist", postgresql_ops={}
    )
    # Vehicles and drivers refer to each other, so this key follows both tables.
    op.create_foreign_key("fk_vehicles_driver_id", "vehicles", "drivers", ["driver_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_vehicles_driver_id", "vehicles", type_="foreignkey")
    op.drop_geospatial_index(
        "idx_route_stops_point", table_name="route_stops", postgresql_using="gist", column_name="point"
    )
    op.drop_geospatial_table("route_stops")
    op.drop_index(op.f("ix_payments_invoice_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_company_id"), table_name="payments")
    op.drop_table("payments")
    op.drop_index(op.f("ix_invoice_lines_invoice_id"), table_name="invoice_lines")
    op.drop_table("invoice_lines")
    op.drop_index(op.f("ix_dispute_evidence_dispute_id"), table_name="dispute_evidence")
    op.drop_table("dispute_evidence")
    op.drop_index(op.f("ix_warehouse_bookings_warehouse_id"), table_name="warehouse_bookings")
    op.drop_index(op.f("ix_warehouse_bookings_company_id"), table_name="warehouse_bookings")
    op.drop_table("warehouse_bookings")
    op.drop_index(op.f("ix_transport_documents_shipment_id"), table_name="transport_documents")
    op.drop_table("transport_documents")
    op.drop_index(op.f("ix_stock_units_warehouse_id"), table_name="stock_units")
    op.drop_index(op.f("ix_stock_units_owner_id"), table_name="stock_units")
    op.drop_index(op.f("ix_stock_units_consolidation_code"), table_name="stock_units")
    op.drop_table("stock_units")
    op.drop_index(op.f("ix_shipment_events_shipment_id"), table_name="shipment_events")
    op.drop_table("shipment_events")
    op.drop_index(op.f("ix_routes_company_id"), table_name="routes")
    op.drop_geospatial_index("idx_routes_path", table_name="routes", postgresql_using="gist", column_name="path")
    op.drop_geospatial_table("routes")
    op.drop_index(
        "uq_invoice_shipment_pair",
        table_name="invoices",
        postgresql_where=sa.text("shipment_id IS NOT NULL AND status <> 'cancelled'"),
    )
    op.drop_index(op.f("ix_invoices_status"), table_name="invoices")
    op.drop_index(op.f("ix_invoices_shipment_id"), table_name="invoices")
    op.drop_index(op.f("ix_invoices_recipient_id"), table_name="invoices")
    op.drop_index(op.f("ix_invoices_issuer_id"), table_name="invoices")
    op.drop_index(op.f("ix_invoices_due_on"), table_name="invoices")
    op.drop_table("invoices")
    op.drop_index("ix_gps_vehicle_time", table_name="gps_positions")
    op.drop_index("ix_gps_shipment_time", table_name="gps_positions")
    op.drop_geospatial_index(
        "idx_gps_positions_point", table_name="gps_positions", postgresql_using="gist", column_name="point"
    )
    op.drop_geospatial_table("gps_positions")
    op.drop_index(op.f("ix_expenses_vehicle_id"), table_name="expenses")
    op.drop_index(op.f("ix_expenses_shipment_id"), table_name="expenses")
    op.drop_index(op.f("ix_expenses_incurred_on"), table_name="expenses")
    op.drop_index(op.f("ix_expenses_company_id"), table_name="expenses")
    op.drop_table("expenses")
    op.drop_index(op.f("ix_disputes_status"), table_name="disputes")
    op.drop_index(op.f("ix_disputes_shipment_id"), table_name="disputes")
    op.drop_table("disputes")
    op.drop_index(op.f("ix_customs_records_shipment_id"), table_name="customs_records")
    op.drop_table("customs_records")
    op.drop_index(op.f("ix_carrier_ratings_subject_id"), table_name="carrier_ratings")
    op.drop_table("carrier_ratings")
    op.drop_index(op.f("ix_shipments_vehicle_id"), table_name="shipments")
    op.drop_index(op.f("ix_shipments_status"), table_name="shipments")
    op.drop_index(op.f("ix_shipments_driver_id"), table_name="shipments")
    op.drop_index(op.f("ix_shipments_customer_id"), table_name="shipments")
    op.drop_index(op.f("ix_shipments_carrier_id"), table_name="shipments")
    op.drop_table("shipments")
    op.drop_index(op.f("ix_marketplace_fees_stream"), table_name="marketplace_fees")
    op.drop_index(op.f("ix_marketplace_fees_company_id"), table_name="marketplace_fees")
    op.drop_table("marketplace_fees")
    op.drop_index(op.f("ix_freight_orders_shipper_id"), table_name="freight_orders")
    op.drop_index(op.f("ix_freight_orders_carrier_id"), table_name="freight_orders")
    op.drop_table("freight_orders")
    op.drop_index(op.f("ix_offer_events_offer_id"), table_name="offer_events")
    op.drop_table("offer_events")
    op.drop_index(op.f("ix_freight_contracts_shipper_id"), table_name="freight_contracts")
    op.drop_index(op.f("ix_freight_contracts_carrier_id"), table_name="freight_contracts")
    op.drop_table("freight_contracts")
    op.drop_table("match_proposals")
    op.drop_index(
        "uq_one_active_offer",
        table_name="freight_offers",
        postgresql_where=sa.text("status IN ('submitted','countered')"),
    )
    op.drop_index(op.f("ix_freight_offers_status"), table_name="freight_offers")
    op.drop_index(op.f("ix_freight_offers_listing_id"), table_name="freight_offers")
    op.drop_index(op.f("ix_freight_offers_carrier_id"), table_name="freight_offers")
    op.drop_table("freight_offers")
    op.drop_index(op.f("ix_warehouses_company_id"), table_name="warehouses")
    op.drop_table("warehouses")
    op.drop_index(op.f("ix_vehicle_availability_vehicle_id"), table_name="vehicle_availability")
    op.drop_index(op.f("ix_vehicle_availability_status"), table_name="vehicle_availability")
    op.drop_index(op.f("ix_vehicle_availability_company_id"), table_name="vehicle_availability")
    op.drop_index(
        "ix_availability_open_from", table_name="vehicle_availability", postgresql_where=sa.text("status = 'open'")
    )
    op.drop_table("vehicle_availability")
    op.drop_index(op.f("ix_maintenance_records_vehicle_id"), table_name="maintenance_records")
    op.drop_table("maintenance_records")
    op.drop_index(op.f("ix_duty_records_driver_id"), table_name="duty_records")
    op.drop_table("duty_records")
    op.drop_index(op.f("ix_driver_documents_driver_id"), table_name="driver_documents")
    op.drop_table("driver_documents")
    op.drop_index("ix_cargo_open_collect", table_name="cargo_listings", postgresql_where=sa.text("status = 'open'"))
    op.drop_index(op.f("ix_cargo_listings_status"), table_name="cargo_listings")
    op.drop_index(op.f("ix_cargo_listings_origin_id"), table_name="cargo_listings")
    op.drop_index(op.f("ix_cargo_listings_destination_id"), table_name="cargo_listings")
    op.drop_index(op.f("ix_cargo_listings_company_id"), table_name="cargo_listings")
    op.drop_table("cargo_listings")
    op.drop_index(op.f("ix_vehicles_type"), table_name="vehicles")
    op.drop_index(op.f("ix_vehicles_status"), table_name="vehicles")
    op.drop_index(op.f("ix_vehicles_company_id"), table_name="vehicles")
    op.drop_geospatial_index(
        "idx_vehicles_last_point", table_name="vehicles", postgresql_using="gist", column_name="last_point"
    )
    op.drop_geospatial_table("vehicles")
    op.drop_table("shippers")
    op.drop_index(op.f("ix_refresh_tokens_user_id"), table_name="refresh_tokens")
    op.drop_index(op.f("ix_refresh_tokens_family_id"), table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_index(op.f("ix_rate_cards_shipper_id"), table_name="rate_cards")
    op.drop_index(op.f("ix_rate_cards_carrier_id"), table_name="rate_cards")
    op.drop_table("rate_cards")
    op.drop_index("ix_notifications_unsent", table_name="notifications", postgresql_where=sa.text("sent_at IS NULL"))
    op.drop_index(op.f("ix_notifications_company_id"), table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("matching_rules")
    op.drop_index(op.f("ix_locations_name_pl"), table_name="locations")
    op.drop_index(op.f("ix_locations_name_en"), table_name="locations")
    op.drop_index(op.f("ix_locations_country"), table_name="locations")
    op.drop_index(op.f("ix_locations_company_id"), table_name="locations")
    op.drop_geospatial_index(
        "idx_locations_point", table_name="locations", postgresql_using="gist", column_name="point"
    )
    op.drop_geospatial_table("locations")
    op.drop_index(op.f("ix_drivers_company_id"), table_name="drivers")
    op.drop_table("drivers")
    op.drop_index(op.f("ix_company_accounts_company_id"), table_name="company_accounts")
    op.drop_table("company_accounts")
    op.drop_table("carriers")
    op.drop_index(op.f("ix_audit_logs_company_id"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_action"), table_name="audit_logs")
    op.drop_index("ix_audit_entity", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_table("role_permissions")
    op.drop_index(op.f("ix_companies_verification"), table_name="companies")
    op.drop_index(op.f("ix_companies_legal_name"), table_name="companies")
    op.drop_table("companies")
    op.drop_table("users")
    op.drop_table("tax_rules")
    op.drop_table("roles")
    op.drop_table("permissions")
    op.drop_index(op.f("ix_market_observations_observed_on"), table_name="market_observations")
    op.drop_index("ix_market_lane_date", table_name="market_observations")
    op.drop_table("market_observations")
    op.drop_table("fx_rates")
    op.drop_table("fuel_prices")
    op.drop_table("fee_rules")
