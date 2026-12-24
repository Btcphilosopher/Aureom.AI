package com.polskitechnologies.freight.navigation

import com.polskitechnologies.freight.domain.Area
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse

class NavigatorTest {
    @Test
    fun backLeadsHome() {
        val navigator = Navigator(Area.Overview)
        navigator.select(Area.Exchange)
        navigator.open(Route.CargoDetails("1"))
        navigator.open(Route.CargoDetails("1"))
        navigator.back()
        assertEquals<Route>(Route.Section(Area.Exchange), navigator.current)
        navigator.back()
        navigator.back()
        assertEquals<Route>(Route.Section(Area.Overview), navigator.current)
        assertFalse(navigator.canGoBack)
    }

    @Test
    fun choosingAnAreaLeavesDetails() {
        val navigator = Navigator(Area.Overview)
        navigator.open(Route.ShipmentDetails("1"))
        navigator.select(Area.Finance)
        navigator.back()
        assertEquals<Route>(Route.Section(Area.Overview), navigator.current)
    }
}
