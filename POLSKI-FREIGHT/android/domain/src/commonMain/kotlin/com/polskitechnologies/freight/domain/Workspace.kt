package com.polskitechnologies.freight.domain

/** The areas of the application. Which of them a person sees follows from their permissions. */
enum class Area(private vararg val needs: String) {
    Overview("market:read", "finance:read", "warehouse:read"),
    Jobs("duty:own"),
    Exchange("market:read"),
    Shipments("shipments:read"),
    Fleet("fleet:read"),
    Drivers("drivers:read"),
    Routes("routes:plan"),
    Pricing("pricing:use"),
    Warehouses("warehouse:read", "market:read"),
    Finance("finance:read"),
    Analytics("analytics:read"),
    Administration("platform:admin"),
    Settings;

    fun openTo(me: Profile) = needs.isEmpty() || me.can(*needs)
}

/** One workspace per kind of user: the same areas, ordered by what that person does first. */
enum class Workspace(val roles: Set<String>, private val order: List<Area>) {
    Shipper(setOf("shipper_manager"), listOf(Area.Overview, Area.Exchange, Area.Shipments, Area.Pricing, Area.Finance)),
    Carrier(setOf("carrier_manager"), listOf(Area.Overview, Area.Exchange, Area.Shipments, Area.Fleet, Area.Drivers)),
    Forwarder(setOf("forwarder_manager"), listOf(Area.Overview, Area.Exchange, Area.Shipments, Area.Pricing, Area.Finance)),
    Dispatcher(setOf("dispatcher"), listOf(Area.Shipments, Area.Overview, Area.Fleet, Area.Drivers, Area.Routes)),
    Driver(setOf("driver"), listOf(Area.Jobs)),
    WarehouseManager(setOf("warehouse_manager"), listOf(Area.Warehouses, Area.Overview, Area.Shipments)),
    Finance(setOf("finance"), listOf(Area.Finance, Area.Overview, Area.Shipments, Area.Pricing)),
    Administrator(setOf("platform_admin"), listOf(Area.Administration, Area.Overview, Area.Exchange, Area.Shipments));

    companion object {
        fun of(me: Profile): Workspace = entries.firstOrNull { me.role in it.roles } ?: Shipper

        fun areas(me: Profile): List<Area> {
            val first = of(me).order
            // A driver works from the job list alone; the shipment table would only repeat it.
            val hidden = if (of(me) == Driver) setOf(Area.Shipments) else emptySet()
            return (first + Area.entries).distinct().filter { it.openTo(me) && it !in hidden }
        }
    }
}

/** Order in which competing quotes are shown to a shipper. */
enum class OfferOrder { Price, Delivery, Score }

fun List<Offer>.ranked(order: OfferOrder): List<Offer> {
    val by: Comparator<Offer> = when (order) {
        OfferOrder.Price -> compareBy { it.priceEur ?: Double.MAX_VALUE }
        OfferOrder.Delivery -> compareBy { it.deliverAt }
        OfferOrder.Score -> compareByDescending { it.carrierScore ?: 0.0 }
    }
    return sortedWith(compareByDescending<Offer> { it.open }.then(by))
}

/** True when the offer waits for [companyId]'s answer rather than the other party's. */
fun Offer.awaits(companyId: String): Boolean = open && (carrier.id == companyId) == (proposedBy == "shipper")
