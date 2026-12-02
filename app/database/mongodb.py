"""
MongoDB database connection
"""

from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
from app.core.config import MONGODB_URL, MONGODB_DATABASE

client: MongoClient = MongoClient(MONGODB_URL)
database: Database = client[MONGODB_DATABASE]
users_collection: Collection = database["users"]
refresh_tokens_collection: Collection = database["refresh_tokens"]
appliances_collection: Collection = database["appliances"]
monthly_energy_collection: Collection = database["monthly_energy"]
saving_tips_collection: Collection = database["saving_tips"]
saving_tip_sessions_collection: Collection = database["saving_tip_sessions"]
saving_tip_guards_collection: Collection = database["saving_tip_guards"]
content_items_collection: Collection = database["content_items"]
appliance_presets_collection: Collection = database["appliance_presets"]
electricity_rates_collection: Collection = database["electricity_rates"]
system_settings_collection: Collection = database["system_settings"]
audit_logs_collection: Collection = database["audit_logs"]
support_tickets_collection: Collection = database["support_tickets"]
bills_collection: Collection = database["bills"]
conversations_collection: Collection = database["conversations"]
challenges_collection: Collection = database["savings_challenges"]

# Authentication checks the active account and its session version on each request.
users_collection.create_index("id")

# Create partial unique index on google_id field for Google-linked accounts
users_collection.create_index(
    "google_id",
    unique=True,
    partialFilterExpression={"google_id": {"$type": "string"}},
)

# Create TTL index on expires_at field.
# MongoDB automatically removes expired refresh tokens in the background.
refresh_tokens_collection.create_index("expires_at", expireAfterSeconds=0)

# Create index on appliances for user lookup efficiency
appliances_collection.create_index([("user_id", 1), ("is_active", 1)])

# Create compound unique index on user_id and month for snapshots
monthly_energy_collection.create_index([("user_id", 1), ("month", 1)], unique=True)

# Create indexes on saving_tips for efficiency
saving_tips_collection.create_index([("user_id", 1), ("status", 1)])
saving_tips_collection.create_index([("appliance_id", 1)])
saving_tips_collection.create_index([("session_id", 1)])
saving_tips_collection.create_index("dedup_key", unique=True,
                                  partialFilterExpression={"dedup_key": {"$type": "string"}})

# Create indexes on saving_tip_sessions for user session queries
saving_tip_sessions_collection.create_index([("user_id", 1), ("started_at", -1)])

# Create index on content_items for published content lookups by type
content_items_collection.create_index(
    [("type", 1), ("is_published", 1), ("sort_order", 1)]
)

# Create index on appliance presets for the household picker
appliance_presets_collection.create_index([("is_active", 1), ("category", 1)])

# One rate per provider per start date; newest first per provider
electricity_rates_collection.create_index(
    [("provider", 1), ("effective_from", -1)], unique=True
)

# Audit log entries expire after a year; also serves newest-first listing
audit_logs_collection.create_index("created_at", expireAfterSeconds=365 * 24 * 60 * 60)
audit_logs_collection.create_index([("category", 1), ("created_at", -1)])

# Support tickets: a household's own list, and the admin queue by status
support_tickets_collection.create_index([("user_id", 1), ("created_at", -1)])
support_tickets_collection.create_index([("status", 1), ("updated_at", -1)])

# One bill per household per billing month
bills_collection.create_index([("user_id", 1), ("billing_month", -1)], unique=True)

conversations_collection.create_index("id", unique=True)
conversations_collection.create_index([("user_id", 1), ("deleted", 1), ("updated_at", -1)])
challenges_collection.create_index("id", unique=True)
challenges_collection.create_index([("user_id", 1), ("request_id", 1)], unique=True)
challenges_collection.create_index(
    "user_id", unique=True, partialFilterExpression={"is_open": True}, name="one_open_challenge",
)
challenges_collection.create_index([("user_id", 1), ("started_at", -1)])

# Shared plan catalogue, subscription entitlements and demo receipts.
subscription_plans_collection: Collection = database["subscription_plans"]
subscription_accounts_collection: Collection = database["subscription_accounts"]
subscription_plans_collection.create_index("code", unique=True)
subscription_accounts_collection.create_index("user_id", unique=True)

subscription_checkouts_collection = database["subscription_checkouts"]
subscription_checkouts_collection.create_index(
    [("mode", 1), ("user_id", 1)], unique=True, partialFilterExpression={"open": True}
)
for field in ("provider_checkout_id", "provider_payment_id"):
    subscription_checkouts_collection.create_index(
        field, unique=True, partialFilterExpression={field: {"$type": "string"}}
    )
subscription_checkouts_collection.create_index([("mode", 1), ("status", 1), ("paid_at", 1)])
