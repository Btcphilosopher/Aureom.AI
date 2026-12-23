package com.polskitechnologies.freight.domain

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class WorkspaceTest {
    private fun profile(role: String, vararg permissions: String) =
        Profile("u", "a@b.pl", "A", "pl", false, "c", "C", "carrier", "verified", "PLN", true, role, permissions.toSet(), emptyList())

    private fun offer(price: Double, by: String = "carrier", status: String = "submitted", score: Double = 50.0) = Offer(
        id = "$price", listingId = "l", listingReference = "PF", lane = "A → B", carrier = CompanyRef("carrier-1", "X", "PL", "Łódź", "verified", true),
        pricingModel = "spot", price = price, currency = "EUR", collectAt = "2026-01-01T00:00:00Z", deliverAt = "2026-01-02T00:00:00Z",
        status = status, proposedBy = by, validUntil = "2026-01-01T00:00:00Z", priceEur = price, carrierScore = score,
    )

    @Test
    fun everyRoleHasItsOwnWorkspace() {
        val roles = listOf("shipper_manager", "carrier_manager", "forwarder_manager", "dispatcher", "driver", "warehouse_manager", "finance", "platform_admin")
        assertEquals(roles.size, roles.map { Workspace.of(profile(it)) }.distinct().size)
    }

    @Test
    fun driversSeeTheirJobsOnly() {
        val areas = Workspace.areas(profile("driver", "shipments:read", "shipments:status", "documents:write", "duty:own"))
        assertEquals(listOf(Area.Jobs, Area.Settings), areas)
    }

    @Test
    fun areasNeedPermission() {
        val areas = Workspace.areas(profile("finance", "finance:read", "shipments:read", "analytics:read", "pricing:use"))
        assertEquals(Area.Finance, areas.first())
        assertFalse(Area.Fleet in areas || Area.Administration in areas || Area.Exchange in areas)
    }

    @Test
    fun openQuotesComeFirst() {
        val ranked = listOf(offer(900.0, status = "rejected"), offer(1200.0), offer(1100.0)).ranked(OfferOrder.Price)
        assertEquals(listOf(1100.0, 1200.0, 900.0), ranked.map { it.price })
    }

    @Test
    fun onlyTheOtherSideMayAnswer() {
        assertTrue(offer(1.0, by = "carrier").awaits("shipper-1"))
        assertFalse(offer(1.0, by = "carrier").awaits("carrier-1"))
        assertTrue(offer(1.0, by = "shipper").awaits("carrier-1"))
        assertFalse(offer(1.0, by = "carrier", status = "accepted").awaits("shipper-1"))
    }
}
