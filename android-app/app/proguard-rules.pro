# Add project specific ProGuard rules here.
# You can control the set of applied configuration files using the
# proguardFiles setting in build.gradle.kts.
#
# For more details, see:
#   http://developer.android.com/guide/developing/tools/proguard

-keepattributes *Annotation*,Signature,InnerClasses,EnclosingMethod

# Retrofit & Gson
-keepclassmembers class * {
    @com.google.gson.annotations.SerializedName <fields>;
}
-dontwarn retrofit2.**
-dontwarn okhttp3.**
-dontwarn okio.**
-keep class com.google.gson.** { *; }

# WebRTC JNI and native wrappers
-keep class org.webrtc.** { *; }
-dontwarn org.webrtc.**

# Narrow R8 rule for @JsonAdapter(IceServerDeserializer::class) reflective instantiation
-keep class com.nexora.ai.remote.IceServerDeserializer {
    <init>();
    public *;
}
