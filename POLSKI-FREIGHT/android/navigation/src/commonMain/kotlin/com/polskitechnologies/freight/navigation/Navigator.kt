package com.polskitechnologies.freight.navigation

import androidx.compose.runtime.mutableStateListOf
import com.polskitechnologies.freight.domain.Area

/** A place in the application. */
sealed interface Route {
    val area: Area

    data class Section(override val area: Area) : Route

    data class CargoDetails(val id: String) : Route {
        override val area get() = Area.Exchange
    }

    data class ShipmentDetails(val id: String, override val area: Area = Area.Shipments) : Route

    data class VehicleDetails(val id: String) : Route {
        override val area get() = Area.Fleet
    }

    data class DriverDetails(val id: String) : Route {
        override val area get() = Area.Drivers
    }

    data class WarehouseDetails(val id: String) : Route {
        override val area get() = Area.Warehouses
    }
}

/** The stack of places a person has opened. Choosing an area starts it over; the first area stays at the bottom. */
class Navigator(private val home: Area) {
    private val stack = mutableStateListOf<Route>(Route.Section(home))

    val current: Route get() = stack.last()
    val canGoBack: Boolean get() = stack.size > 1

    fun open(route: Route) {
        if (route != current) stack += route
    }

    fun select(area: Area) {
        stack.clear()
        stack += Route.Section(home)
        if (area != home) stack += Route.Section(area)
    }

    fun back() {
        if (canGoBack) stack.removeAt(stack.lastIndex)
    }
}
