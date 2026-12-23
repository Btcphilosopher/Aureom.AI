package com.polskitechnologies.freight.app

import android.app.Application
import com.polskitechnologies.freight.data.KeystoreSession
import com.polskitechnologies.freight.data.Services
import com.polskitechnologies.freight.data.freightDatabase

class FreightApplication : Application() {
    val services by lazy { Services(KeystoreSession(this), freightDatabase(this), BuildConfig.SERVER) }
}
