plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.nexora.ai"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.nexora.ai"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        vectorDrawables {
            useSupportLibrary = true
        }
    }

    val keystorePath = System.getenv("NEXORA_KEYSTORE_PATH")
        ?: System.getenv("NEXORA_KEYSTORE_FILE")
        ?: (project.findProperty("nexora.keystorePath") as String?)
    val keystorePassword = System.getenv("NEXORA_KEYSTORE_PASSWORD")
        ?: (project.findProperty("nexora.keystorePassword") as String?)
    val keyAlias = System.getenv("NEXORA_KEY_ALIAS")
        ?: (project.findProperty("nexora.keyAlias") as String?)
    val keyPassword = System.getenv("NEXORA_KEY_PASSWORD")
        ?: (project.findProperty("nexora.keyPassword") as String?)
    val hasReleaseSigningCredentials = !keystorePath.isNullOrBlank() &&
        !keystorePassword.isNullOrBlank() &&
        !keyAlias.isNullOrBlank() &&
        !keyPassword.isNullOrBlank() &&
        file(keystorePath).isFile

    signingConfigs {
        if (hasReleaseSigningCredentials) {
            create("release") {
                storeFile = file(keystorePath!!)
                storePassword = keystorePassword
                this.keyAlias = keyAlias
                this.keyPassword = keyPassword
                enableV1Signing = true
                enableV2Signing = true
                enableV3Signing = true
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            // Never fall back to debug signing config
            signingConfig = signingConfigs.findByName("release")
        }
        debug {
            applicationIdSuffix = ".debug"
            isDebuggable = true
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.12.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.7.0")
    implementation("androidx.activity:activity-compose:1.8.2")
    
    // Compose BOM & UI
    implementation(platform("androidx.compose:compose-bom:2023.10.01"))
    implementation("androidx.compose.animation:animation")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3:1.2.0")
    implementation("androidx.navigation:navigation-compose:2.7.6")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.7.0")
    implementation("androidx.security:security-crypto:1.1.0-alpha06")

    // Networking (Retrofit & OkHttp)
    implementation("com.squareup.retrofit2:retrofit:2.9.0")
    implementation("com.squareup.retrofit2:converter-gson:2.9.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.okhttp3:logging-interceptor:4.12.0")

    // CameraX & ML Kit Barcode Scanning for QR
    implementation("androidx.camera:camera-core:1.3.1")
    implementation("androidx.camera:camera-camera2:1.3.1")
    implementation("androidx.camera:camera-lifecycle:1.3.1")
    implementation("androidx.camera:camera-view:1.3.1")
    implementation("com.google.mlkit:barcode-scanning:17.2.0")

    // WebRTC Android SDK (Maven Central replacement for retired JCenter org.webrtc:google-webrtc:1.0.32006)
    implementation("io.github.webrtc-sdk:android:125.6422.07")

    // Testing
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.7.3")
    testImplementation("org.mockito:mockito-core:5.8.0")
    androidTestImplementation("androidx.test.ext:junit:1.1.5")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.1")
    androidTestImplementation(platform("androidx.compose:compose-bom:2023.10.01"))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}

val verifyReleaseSigningConfig = tasks.register("verifyReleaseSigningConfig") {
    group = "verification"
    description = "Fails production release builds clearly when owner-controlled keystore credentials are absent."
    doLast {
        val ksPath = System.getenv("NEXORA_KEYSTORE_PATH")
            ?: System.getenv("NEXORA_KEYSTORE_FILE")
            ?: (project.findProperty("nexora.keystorePath") as String?)
        val ksPass = System.getenv("NEXORA_KEYSTORE_PASSWORD")
            ?: (project.findProperty("nexora.keystorePassword") as String?)
        val kAlias = System.getenv("NEXORA_KEY_ALIAS")
            ?: (project.findProperty("nexora.keyAlias") as String?)
        val kPass = System.getenv("NEXORA_KEY_PASSWORD")
            ?: (project.findProperty("nexora.keyPassword") as String?)
        val allowUnsigned = (System.getenv("NEXORA_ALLOW_UNSIGNED_RELEASE")
            ?: (project.findProperty("nexora.allowUnsignedRelease") as String?)
            ?: "false").equals("true", ignoreCase = true)

        val missing = mutableListOf<String>()
        if (ksPath.isNullOrBlank()) missing.add("NEXORA_KEYSTORE_PATH")
        else if (!file(ksPath).isFile) missing.add("NEXORA_KEYSTORE_PATH (file not found: $ksPath)")
        if (ksPass.isNullOrBlank()) missing.add("NEXORA_KEYSTORE_PASSWORD")
        if (kAlias.isNullOrBlank()) missing.add("NEXORA_KEY_ALIAS")
        if (kPass.isNullOrBlank()) missing.add("NEXORA_KEY_PASSWORD")

        if (missing.isNotEmpty() && !allowUnsigned) {
            throw GradleException(
                "Production release signing blocked: Missing required signing credentials ${missing}. " +
                "Refusing to fall back to debug signing or emit an unverified production artifact. " +
                "Provide owner-controlled keystore credentials via environment variables, or pass " +
                "-Pnexora.allowUnsignedRelease=true for explicitly unsigned R8 verification."
            )
        }
    }
}

tasks.matching { it.name == "packageRelease" || it.name == "signReleaseBundle" || it.name == "packageReleaseBundle" }.configureEach {
    dependsOn(verifyReleaseSigningConfig)
}

