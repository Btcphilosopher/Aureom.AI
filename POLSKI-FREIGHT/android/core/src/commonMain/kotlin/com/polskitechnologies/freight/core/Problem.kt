package com.polskitechnologies.freight.core

/** A refused or failed request. [message] is already in the reader's language when the server sent it. */
class Problem(
    val code: String,
    override val message: String = code,
    val fields: Map<String, String> = emptyMap(),
    val details: String? = null,
) : Exception(message) {
    val offline get() = code == OFFLINE

    companion object {
        const val OFFLINE = "offline"
    }
}
