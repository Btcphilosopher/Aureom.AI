package com.polskitechnologies.freight.domain

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

// The API's vocabulary. Codes (statuses, vehicle types …) stay strings: a newer server may know more of them.

@Serializable
data class Tokens(@SerialName("access_token") val access: String, @SerialName("refresh_token") val refresh: String)

@Serializable
data class Membership(@SerialName("company_id") val companyId: String, @SerialName("company_name") val companyName: String, val role: String)

@Serializable
data class Profile(
    @SerialName("user_id") val userId: String,
    val email: String,
    @SerialName("full_name") val fullName: String,
    val locale: String,
    @SerialName("mfa_enabled") val mfaEnabled: Boolean,
    @SerialName("company_id") val companyId: String,
    @SerialName("company_name") val companyName: String,
    @SerialName("company_kind") val companyKind: String,
    @SerialName("company_verification") val verification: String,
    @SerialName("company_currency") val currency: String,
    @SerialName("company_is_synthetic") val synthetic: Boolean,
    val role: String,
    val permissions: Set<String>,
    val memberships: List<Membership>,
) {
    fun can(vararg any: String) = any.any { it in permissions }
}

@Serializable
data class Place(
    val id: String,
    @SerialName("name_pl") val namePl: String,
    @SerialName("name_en") val nameEn: String,
    val country: String,
    val region: String? = null,
    val kind: String,
    val lat: Double,
    val lon: Double,
)

@Serializable
data class CompanyRef(
    val id: String,
    @SerialName("legal_name") val name: String,
    val country: String,
    val city: String,
    val verification: String,
    @SerialName("is_synthetic") val synthetic: Boolean,
)

@Serializable
data class Cargo(
    val id: String,
    val reference: String,
    val company: CompanyRef,
    val origin: Place,
    val destination: Place,
    @SerialName("collect_at") val collectAt: String,
    @SerialName("deliver_by") val deliverBy: String,
    val description: String,
    @SerialName("weight_kg") val weightKg: Int,
    @SerialName("volume_m3") val volume: Double,
    val pallets: Int,
    @SerialName("loading_requirements") val loading: List<String>,
    @SerialName("unloading_requirements") val unloading: List<String>,
    @SerialName("vehicle_types") val vehicleTypes: List<String>,
    val equipment: List<String>,
    @SerialName("temp_min_c") val tempMin: Double? = null,
    @SerialName("temp_max_c") val tempMax: Double? = null,
    @SerialName("adr_class") val adrClass: String? = null,
    @SerialName("pricing_model") val pricingModel: String,
    val price: Double? = null,
    @SerialName("unit_rate") val unitRate: Double? = null,
    val currency: String,
    @SerialName("distance_km") val distanceKm: Double? = null,
    @SerialName("payment_terms_days") val paymentDays: Int,
    val instructions: String? = null,
    @SerialName("instant_booking") val instantBooking: Boolean,
    val premium: Boolean,
    val status: String,
    @SerialName("active_offers") val activeOffers: Int? = null,
)

@Serializable
data class VehicleBrief(
    val id: String,
    val registration: String,
    val type: String,
    @SerialName("capacity_kg") val capacityKg: Int,
    @SerialName("volume_m3") val volume: Double,
    @SerialName("pallet_places") val palletPlaces: Int,
    val equipment: List<String>,
    @SerialName("temp_min_c") val tempMin: Double? = null,
    @SerialName("temp_max_c") val tempMax: Double? = null,
)

@Serializable
data class Capacity(
    val id: String,
    val reference: String,
    val company: CompanyRef,
    val vehicle: VehicleBrief,
    @SerialName("current_location") val current: Place,
    @SerialName("next_location") val next: Place? = null,
    val destination: Place? = null,
    @SerialName("available_from") val from: String,
    @SerialName("available_until") val until: String,
    @SerialName("available_weight_kg") val weightKg: Int,
    @SerialName("available_volume_m3") val volume: Double,
    @SerialName("preferred_countries") val countries: List<String>,
    @SerialName("rate_per_km") val ratePerKm: Double,
    @SerialName("minimum_charge") val minimumCharge: Double,
    val currency: String,
    val premium: Boolean,
    val status: String,
)

@Serializable
data class Offer(
    val id: String,
    @SerialName("listing_id") val listingId: String,
    @SerialName("listing_reference") val listingReference: String,
    val lane: String,
    val carrier: CompanyRef,
    @SerialName("pricing_model") val pricingModel: String,
    val price: Double,
    val currency: String,
    @SerialName("collect_at") val collectAt: String,
    @SerialName("deliver_at") val deliverAt: String,
    val conditions: String? = null,
    val status: String,
    @SerialName("proposed_by") val proposedBy: String,
    @SerialName("valid_until") val validUntil: String,
    @SerialName("price_eur") val priceEur: Double? = null,
    @SerialName("price_per_km_eur") val pricePerKmEur: Double? = null,
    @SerialName("carrier_score") val carrierScore: Double? = null,
    @SerialName("carrier_shipments") val carrierShipments: Int? = null,
    @SerialName("insurance_amount") val insuranceAmount: Double? = null,
    @SerialName("insurance_currency") val insuranceCurrency: String? = null,
) {
    val open get() = status == "submitted" || status == "countered"
}

@Serializable
data class OfferEvent(
    @SerialName("created_at") val at: String,
    val action: String,
    @SerialName("actor_company_id") val actor: String,
    val price: Double,
    val currency: String,
)

@Serializable
data class Contract(
    val id: String,
    val reference: String,
    val shipper: CompanyRef,
    val carrier: CompanyRef,
    val price: Double,
    val currency: String,
    val basis: String,
    @SerialName("order_reference") val orderReference: String? = null,
    @SerialName("shipment_reference") val shipmentReference: String? = null,
    @SerialName("shipment_id") val shipmentId: String? = null,
    @SerialName("created_at") val createdAt: String,
)

@Serializable
data class ScoreComponent(val name: String, val points: Double, val max: Double)

@Serializable
data class Match(
    val cargo: Cargo,
    val vehicle: Capacity,
    val score: Double,
    val components: List<ScoreComponent>,
    @SerialName("empty_km") val emptyKm: Double,
    @SerialName("loaded_km") val loadedKm: Double,
    @SerialName("transit_minutes") val transitMinutes: Double,
    @SerialName("fuel_cost_eur") val fuel: Double,
    @SerialName("toll_cost_eur") val toll: Double,
    @SerialName("driver_cost_eur") val driver: Double,
    @SerialName("vehicle_cost_eur") val vehicleCost: Double,
    @SerialName("operating_cost_eur") val operatingCost: Double,
    @SerialName("price_basis_eur") val price: Double,
    @SerialName("estimated_margin_eur") val margin: Double,
)

@Serializable
data class Matches(val matches: List<Match>, val considered: Int, val excluded: Map<String, Int>)

@Serializable
data class Proposal(
    val id: String,
    val listing: Cargo,
    val availability: Capacity,
    val score: Double,
    val price: Double,
    val currency: String,
    val status: String,
    @SerialName("shipper_approved") val shipperApproved: Boolean,
    @SerialName("carrier_approved") val carrierApproved: Boolean,
    @SerialName("by_standing_rule") val standingRule: Boolean,
)

@Serializable
data class MatchingRule(
    val side: String,
    val mode: String,
    @SerialName("min_score") val minScore: Int,
    @SerialName("max_empty_km") val maxEmptyKm: Int,
    @SerialName("rate_limit_eur_km") val rateLimit: Double? = null,
)

@Serializable
data class Shipment(
    val id: String,
    val reference: String,
    val status: String,
    val customer: CompanyRef,
    val carrier: CompanyRef? = null,
    @SerialName("vehicle_id") val vehicleId: String? = null,
    @SerialName("vehicle_registration") val registration: String? = null,
    @SerialName("driver_name") val driverName: String? = null,
    val origin: Place,
    val destination: Place,
    val cargo: String,
    @SerialName("weight_kg") val weightKg: Int,
    val pallets: Int,
    val price: Double? = null,
    val currency: String? = null,
    @SerialName("scheduled_collection") val collection: String,
    @SerialName("scheduled_delivery") val delivery: String,
    @SerialName("delivered_at") val deliveredAt: String? = null,
    val eta: String? = null,
    val delayed: Boolean,
    // Only present in the detail view.
    val events: List<ShipmentEvent> = emptyList(),
    val documents: List<TransportDocument> = emptyList(),
    val customs: List<Customs> = emptyList(),
    val disputes: List<Dispute> = emptyList(),
    @SerialName("next_statuses") val nextStatuses: List<String> = emptyList(),
    @SerialName("documents_required") val documentsRequired: List<String> = emptyList(),
    @SerialName("customs_required") val customsRequired: Boolean = false,
    val reviewed: Boolean = false,
)

@Serializable
data class ShipmentEvent(@SerialName("created_at") val at: String, val kind: String, val status: String? = null, val note: String? = null, val data: JsonObject)

@Serializable
data class TransportDocument(
    val id: String,
    val kind: String,
    val filename: String,
    @SerialName("size_bytes") val size: Int,
    @SerialName("generated_draft") val draft: Boolean,
    @SerialName("created_at") val at: String,
)

@Serializable
data class Customs(
    val id: String,
    val procedure: String,
    @SerialName("broker_name") val broker: String? = null,
    @SerialName("hs_code") val hsCode: String? = null,
    val mrn: String? = null,
    @SerialName("simulated_ref") val simulatedRef: String? = null,
    val status: String,
)

@Serializable
data class Dispute(
    val id: String,
    @SerialName("shipment_id") val shipmentId: String,
    val category: String,
    val description: String,
    @SerialName("claimed_amount") val amount: Double? = null,
    val currency: String,
    val status: String,
    val resolution: String? = null,
    @SerialName("created_at") val at: String,
)

@Serializable
data class Position(
    val lat: Double,
    val lon: Double,
    val heading: Int? = null,
    @SerialName("speed_kmh") val speed: Int? = null,
    @SerialName("recorded_at") val at: String,
    val source: String,
    val precision: String = "exact",
)

@Serializable
data class Stop(val lat: Double, val lon: Double, val from: String, val minutes: Int)

@Serializable
data class Tracking(
    val position: Position? = null,
    @SerialName("planned_path") val planned: List<List<Double>>,
    @SerialName("actual_path") val actual: List<List<Double>>,
    @SerialName("distance_total_km") val totalKm: Double? = null,
    @SerialName("distance_remaining_km") val remainingKm: Double? = null,
    val progress: Double? = null,
    val eta: String? = null,
    @SerialName("delay_minutes") val delayMinutes: Int? = null,
    @SerialName("deviation_km") val deviationKm: Double? = null,
    @SerialName("off_route") val offRoute: Boolean,
    @SerialName("unexpected_stops") val stops: List<Stop>,
)

@Serializable
data class Milestone(val status: String, val at: String)

@Serializable
data class PublicTracking(
    val reference: String,
    val status: String,
    val origin: String,
    val destination: String,
    @SerialName("scheduled_delivery") val scheduled: String,
    val eta: String? = null,
    @SerialName("delivered_at") val deliveredAt: String? = null,
    val progress: Double? = null,
    val position: Position? = null,
    @SerialName("origin_point") val originPoint: List<Double>,
    @SerialName("destination_point") val destinationPoint: List<Double>,
    val milestones: List<Milestone>,
    @SerialName("contains_simulated_data") val simulated: Boolean,
)

@Serializable
data class Receipt(
    val reference: String,
    val simulated: Boolean,
    @SerialName("message_pl") val messagePl: String,
    @SerialName("message_en") val messageEn: String,
)

@Serializable
data class Vehicle(
    val id: String,
    val registration: String,
    val country: String,
    val vin: String,
    val type: String,
    val manufacturer: String,
    val model: String,
    val year: Int,
    @SerialName("capacity_kg") val capacityKg: Int,
    @SerialName("volume_m3") val volume: Double,
    @SerialName("pallet_places") val palletPlaces: Int,
    @SerialName("gross_weight_t") val grossWeight: Double,
    @SerialName("height_m") val height: Double,
    @SerialName("euro_class") val euroClass: Int,
    val fuel: String,
    @SerialName("consumption_l_100km") val consumption: Double,
    @SerialName("mileage_km") val mileage: Int,
    @SerialName("running_cost_eur_km") val runningCost: Double,
    val equipment: List<String>,
    @SerialName("temp_min_c") val tempMin: Double? = null,
    @SerialName("temp_max_c") val tempMax: Double? = null,
    @SerialName("insurance_policy") val insurancePolicy: String,
    @SerialName("insurance_valid_until") val insuredUntil: String,
    @SerialName("inspection_valid_until") val inspectedUntil: String,
    @SerialName("gps_device_ref") val gpsDevice: String? = null,
    @SerialName("driver_id") val driverId: String? = null,
    @SerialName("driver_name") val driverName: String? = null,
    val status: String,
    @SerialName("current_shipment") val shipment: String? = null,
    val alerts: List<String> = emptyList(),
)

@Serializable
data class Maintenance(
    val id: String,
    val kind: String,
    @SerialName("scheduled_on") val scheduledOn: String,
    @SerialName("completed_on") val completedOn: String? = null,
    val cost: Double? = null,
    val currency: String,
)

@Serializable
data class Utilisation(
    val registration: String,
    val type: String,
    val trips: Int,
    @SerialName("loaded_km") val loadedKm: Double,
    val utilisation: Double,
    @SerialName("weight_utilisation") val weightUtilisation: Double? = null,
    val revenue: Double,
    @SerialName("direct_costs") val directCosts: Double,
    @SerialName("estimated_running_costs") val estimatedCosts: Double,
    @SerialName("gross_contribution") val contribution: Double,
    @SerialName("litres_per_100km") val consumption: Double? = null,
)

@Serializable
data class UtilisationReport(val days: Int, val currency: String, val vehicles: List<Utilisation>, @SerialName("fleet_utilisation") val fleet: Double)

@Serializable
data class DriverPaper(val kind: String, val number: String? = null, @SerialName("valid_until") val validUntil: String? = null)

@Serializable
data class DutyFinding(val code: String, val severity: String, val at: String, val hours: Double)

@Serializable
data class Compliance(
    @SerialName("driving_today_h") val today: Double,
    @SerialName("driving_week_h") val week: Double,
    @SerialName("driving_fortnight_h") val fortnight: Double,
    @SerialName("continuous_driving_h") val continuous: Double,
    @SerialName("remaining_today_h") val leftToday: Double,
    @SerialName("remaining_week_h") val leftWeek: Double,
    val findings: List<DutyFinding>,
)

@Serializable
data class DriverProfile(
    val id: String,
    @SerialName("full_name") val name: String,
    val phone: String? = null,
    val employment: String,
    @SerialName("licence_no") val licenceNo: String,
    @SerialName("licence_categories") val categories: List<String>,
    @SerialName("licence_valid_until") val licenceUntil: String,
    val languages: List<String>,
    @SerialName("hourly_cost_eur") val hourlyCost: Double,
    @SerialName("is_active") val active: Boolean,
    @SerialName("vehicle_registration") val registration: String? = null,
    @SerialName("current_shipment") val shipment: String? = null,
    val available: Boolean,
    val delivered: Int,
    @SerialName("on_time_share") val onTime: Double? = null,
    val documents: List<DriverPaper>,
    val compliance: Compliance? = null,
)

@Serializable
data class Duty(
    val id: String,
    val kind: String,
    @SerialName("starts_at") val start: String,
    @SerialName("ends_at") val end: String,
    val source: String,
    @SerialName("supersedes_id") val supersedes: String? = null,
    val reason: String? = null,
)

@Serializable
data class Warehouse(
    val id: String,
    @SerialName("company_id") val companyId: String,
    @SerialName("company_name") val companyName: String,
    val name: String,
    val location: Place,
    @SerialName("pallet_capacity") val capacity: Int,
    @SerialName("pallets_stored") val stored: Int,
    @SerialName("pallets_free") val free: Int,
    val docks: Int,
    @SerialName("temperature_controlled") val cooled: Boolean,
    @SerialName("customs_warehouse") val customs: Boolean,
    @SerialName("storage_rate_pallet_day") val rate: Double,
    val currency: String,
)

@Serializable
data class DockBooking(
    val id: String,
    val direction: String,
    val dock: Int,
    @SerialName("starts_at") val start: String,
    @SerialName("ends_at") val end: String,
    val pallets: Int,
    val status: String,
    @SerialName("shipment_reference") val shipment: String? = null,
)

@Serializable
data class StockUnit(
    val id: String,
    val code: String,
    val description: String,
    val pallets: Int,
    @SerialName("weight_kg") val weightKg: Int,
    val status: String,
    @SerialName("received_at") val receivedAt: String? = null,
    @SerialName("consolidation_code") val group: String? = null,
)

@Serializable
data class Invoice(
    val id: String,
    val number: String,
    val issuer: CompanyRef,
    val recipient: CompanyRef,
    @SerialName("issued_on") val issuedOn: String,
    @SerialName("due_on") val dueOn: String,
    val currency: String,
    val net: Double,
    val vat: Double,
    val gross: Double,
    val outstanding: Double,
    @SerialName("tax_code") val taxCode: String,
    val status: String,
    val overdue: Boolean,
    @SerialName("factoring_ref") val factoring: String? = null,
    val lines: List<InvoiceLine> = emptyList(),
)

@Serializable
data class InvoiceLine(val description: String, val net: Double)

@Serializable
data class Payment(
    val id: String,
    @SerialName("invoice_id") val invoiceId: String? = null,
    val amount: Double,
    val currency: String,
    @SerialName("received_on") val receivedOn: String,
    val title: String? = null,
    @SerialName("external_ref") val reference: String,
    val status: String,
)

@Serializable
data class Reconciliation(val imported: Int, val duplicates: Int, val matched: Int, val unmatched: Int, val errors: List<String>)

@Serializable
data class Ageing(
    @SerialName("not_due") val notDue: Double,
    @SerialName("days_1_30") val upTo30: Double,
    @SerialName("days_31_60") val upTo60: Double,
    @SerialName("over_60") val over60: Double,
    val total: Double,
    val count: Int,
)

@Serializable
data class FinanceOverview(
    val currency: String,
    val receivable: Ageing,
    val payable: Ageing,
    val revenue: Double,
    val expenses: Map<String, Double>,
    @SerialName("expenses_total") val expensesTotal: Double,
    @SerialName("gross_contribution") val contribution: Double,
    @SerialName("unmatched_payments") val unmatched: Int,
    @SerialName("credit_limit") val creditLimit: Double? = null,
    @SerialName("credit_used") val creditUsed: Double? = null,
    @SerialName("credit_currency") val creditCurrency: String? = null,
)

@Serializable
data class ScheduledPayment(@SerialName("due_on") val dueOn: String, val carrier: String, val amount: Double, val currency: String, val reference: String, val expected: Boolean)

@Serializable
data class VatLine(
    @SerialName("tax_code") val code: String,
    val rate: Double,
    val direction: String,
    val currency: String,
    val net: Double,
    val vat: Double,
    @SerialName("vat_pln") val vatPln: Double,
    @SerialName("note_pl") val notePl: String,
    @SerialName("note_en") val noteEn: String,
)

@Serializable
data class Profitability(
    @SerialName("shipment_id") val shipmentId: String,
    val reference: String,
    val currency: String,
    val revenue: Double,
    @SerialName("revenue_basis") val basis: String,
    val costs: Map<String, Double>,
    @SerialName("costs_total") val costsTotal: Double,
    @SerialName("gross_contribution") val contribution: Double,
    @SerialName("contribution_margin") val margin: Double? = null,
)

@Serializable
data class CostBreakdown(
    val fuel: Double,
    val toll: Double,
    val driver: Double,
    val vehicle: Double,
    val adjustment: Double,
    @SerialName("operating_cost") val total: Double,
)

@Serializable
data class PriceResult(
    val cost: CostBreakdown,
    @SerialName("suggested_price") val suggested: Double,
    val price: Double,
    @SerialName("price_per_km") val perKm: Double,
    @SerialName("price_per_tonne") val perTonne: Double? = null,
    @SerialName("price_per_pallet") val perPallet: Double? = null,
    @SerialName("price_per_cbm") val perCbm: Double? = null,
    @SerialName("gross_contribution") val contribution: Double,
    @SerialName("contribution_margin") val margin: Double,
    val overheads: Double,
    @SerialName("marketplace_fee") val fee: Double,
    @SerialName("estimated_net_profit") val netProfit: Double,
    @SerialName("weight_utilisation") val weightUtilisation: Double,
)

@Serializable
data class PriceInputs(
    @SerialName("distance_km") val distanceKm: Double,
    @SerialName("fuel_eur_l") val fuel: Double,
    @SerialName("toll_eur") val toll: Double,
)

@Serializable
data class Quote(
    val inputs: PriceInputs,
    val result: PriceResult,
    val currency: String,
    @SerialName("price_in_currency") val converted: Double,
    val sources: Map<String, String>,
)

@Serializable
data class Expense(
    val id: String,
    val category: String,
    val amount: Double,
    val currency: String,
    @SerialName("incurred_on") val on: String,
    val description: String? = null,
)

@Serializable
data class TaxRule(val code: String, val rate: Double, @SerialName("note_pl") val notePl: String, @SerialName("note_en") val noteEn: String)

@Serializable
data class CurvePoint(
    val x: Double,
    val revenue: Double,
    @SerialName("operating_cost") val cost: Double,
    @SerialName("gross_contribution") val contribution: Double,
)

@Serializable
data class Coordinate(val lat: Double, val lon: Double)

@Serializable
data class RouteOption(
    val objective: String,
    val km: Double,
    @SerialName("driving_minutes") val drivingMinutes: Double,
    @SerialName("total_minutes") val totalMinutes: Double,
    @SerialName("toll_eur") val toll: Double,
    @SerialName("operating_cost_eur") val cost: Double,
    val roads: List<String>,
    val path: List<Coordinate>,
)

@Serializable
data class RoutePlan(val options: List<RouteOption>)

@Serializable
data class TourVisit(
    val stop: Int,
    @SerialName("location_id") val placeId: String,
    @SerialName("arrive_minute") val arrive: Double,
    @SerialName("load_after_kg") val load: Double,
)

@Serializable
data class Tour(
    val visits: List<TourVisit>,
    val km: Double,
    @SerialName("requested_order_km") val requestedKm: Double,
    @SerialName("total_minutes") val totalMinutes: Double,
    @SerialName("operating_cost_eur") val cost: Double,
)

@Serializable
data class Lane(val origin: String, val destination: String, val orders: Int, val tonnes: Double, @SerialName("rate_eur_km") val rate: Double)

@Serializable
data class Lanes(val lanes: List<Lane>, val until: String? = null, val sources: List<String>)

@Serializable
data class RegionBalance(val region: String, val country: String, val cargo: Int, val vehicles: Int, val ratio: Double)

@Serializable
data class PlaceBalance(val place: String, val country: String, val inbound: Int, val outbound: Int)

@Serializable
data class RankedCarrier(@SerialName("company_id") val id: String, val name: String, val score: Double, val shipments: Int, @SerialName("on_time") val onTime: Double)

@Serializable
data class ModelQuality(
    val method: String,
    val observations: Int,
    @SerialName("mean_absolute_error") val error: Double,
    @SerialName("baseline_error") val baselineError: Double,
    val unit: String,
)

@Serializable
data class PriceEstimate(
    @SerialName("distance_km") val distanceKm: Double,
    @SerialName("rate_eur_km") val rate: Double,
    @SerialName("price_eur") val price: Double,
    @SerialName("low_eur") val low: Double,
    @SerialName("high_eur") val high: Double,
    val quality: ModelQuality,
)

@Serializable
data class WeekVolume(val week: String, val orders: Double, val low: Double? = null, val high: Double? = null)

@Serializable
data class Forecast(val history: List<WeekVolume>, val forecast: List<WeekVolume>, val quality: ModelQuality)

@Serializable
data class Answer(
    val intent: String,
    val text: String,
    val columns: List<String>,
    val rows: List<List<JsonElement>>,
    val assumptions: List<String>,
    val sources: List<String>,
)

@Serializable
data class Dashboard(
    val currency: String,
    @SerialName("period_days") val days: Int,
    @SerialName("freight_orders") val orders: Int,
    @SerialName("active_shipments") val active: Int,
    @SerialName("trucks_available") val trucksAvailable: Int,
    @SerialName("trucks_in_transit") val trucksInTransit: Int,
    @SerialName("market_capacity_kg") val capacityKg: Int,
    @SerialName("unallocated_cargo") val unallocated: Int,
    @SerialName("average_price_per_km") val pricePerKm: Double? = null,
    @SerialName("freight_revenue") val revenue: Double,
    @SerialName("transport_expenditure") val expenditure: Double,
    @SerialName("gross_margin") val margin: Double,
    @SerialName("delayed_shipments") val delayed: Int,
    @SerialName("deliveries_completed") val completed: Int,
    @SerialName("outstanding_invoices") val invoices: Int,
    @SerialName("outstanding_amount") val outstanding: Double,
    @SerialName("active_carriers") val carriers: Int,
    @SerialName("warehouse_pallets_free") val palletsFree: Int,
    @SerialName("warehouse_pallets_total") val palletsTotal: Int,
    @SerialName("contains_synthetic_data") val synthetic: Boolean,
)

@Serializable
data class MapMarker(
    val kind: String,
    val lat: Double,
    val lon: Double,
    val label: String,
    @SerialName("label_en") val labelEn: String,
    val detail: String? = null,
    @SerialName("ref_id") val refId: String? = null,
    val status: String? = null,
    @SerialName("vehicle_type") val vehicleType: String? = null,
    val heading: Int? = null,
    val simulated: Boolean = false,
    val approximate: Boolean = false,
)

@Serializable
data class MapLine(val kind: String, val label: String, val points: List<List<Double>>)

@Serializable
data class MapData(val markers: List<MapMarker>, val lines: List<MapLine>)

@Serializable
data class CarrierPapers(
    @SerialName("licence_no") val licence: String,
    @SerialName("licence_valid_until") val licenceUntil: String,
    @SerialName("insurance_amount") val insurance: Double,
    @SerialName("insurance_currency") val currency: String,
    @SerialName("insurance_valid_until") val insuredUntil: String,
)

@Serializable
data class ShipperTerms(
    @SerialName("credit_limit") val limit: Double,
    @SerialName("credit_currency") val currency: String,
    @SerialName("payment_terms_days") val days: Int,
)

@Serializable
data class Performance(val score: Double, val shipments: Int, val reviews: Int, val components: Map<String, Double>)

@Serializable
data class Company(
    val id: String,
    @SerialName("legal_name") val name: String,
    val country: String,
    val city: String,
    val verification: String,
    @SerialName("is_synthetic") val synthetic: Boolean,
    val kind: String,
    @SerialName("vat_id") val vatId: String,
    val currency: String,
    @SerialName("location_sharing") val sharing: String,
    @SerialName("gps_retention_days") val gpsDays: Int,
    @SerialName("document_retention_days") val documentDays: Int,
    val carrier: CarrierPapers? = null,
    val shipper: ShipperTerms? = null,
    val performance: Performance? = null,
)

@Serializable
data class Member(@SerialName("user_id") val id: String, @SerialName("full_name") val name: String, val email: String, val role: String)

@Serializable
data class FeeRule(
    val id: String,
    val stream: String,
    @SerialName("account_type") val account: String? = null,
    val category: String? = null,
    val percent: Double,
    @SerialName("flat_amount") val flat: Double,
    val currency: String,
)

@Serializable
data class MonthAmount(val month: String, val amount: Double)

@Serializable
data class PlatformRevenue(
    val currency: String,
    val earned: Map<String, Double>,
    val accrued: Double,
    @SerialName("earned_total") val total: Double,
    @SerialName("contract_volume") val volume: Double,
    @SerialName("effective_rate") val rate: Double? = null,
    val monthly: List<MonthAmount>,
)

@Serializable
data class AuditEntry(@SerialName("created_at") val at: String, val action: String, val entity: String, @SerialName("entity_id") val entityId: String, val data: JsonObject)

@Serializable
data class Notice(val id: String, val code: String, val data: Map<String, String>, @SerialName("created_at") val at: String, @SerialName("read_at") val readAt: String? = null)

@Serializable
data class MfaSetup(val secret: String, @SerialName("otpauth_uri") val uri: String)
