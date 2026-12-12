package com.nexora.ai.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ExperimentalGetImage
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation.NavController
import com.google.mlkit.vision.barcode.BarcodeScanner
import com.google.mlkit.vision.barcode.BarcodeScannerOptions
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import com.nexora.ai.pairing.PairingState
import com.nexora.ai.pairing.PairingViewModel
import com.nexora.ai.pairing.PairingViewModelFactory
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DevicePairingScreen(
    navController: NavController,
    viewModel: PairingViewModel = viewModel(
        factory = PairingViewModelFactory(LocalContext.current)
    )
) {
    val context = LocalContext.current
    var hasCameraPermission by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        )
    }

    val launcher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasCameraPermission = granted
        if (granted) {
            viewModel.startScanning()
        } else {
            viewModel.reportScannerError("Camera permission was denied. Enable camera access to scan the pairing QR code.")
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Secure Device Pairing") },
                navigationIcon = {
                    TextButton(onClick = { navController.popBackStack() }) {
                        Text("Back")
                    }
                }
            )
        }
    ) { paddingValues ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(paddingValues)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            when (val currentState = viewModel.state) {
                is PairingState.Idle -> {
                    Text("Pair with Nexora Desktop", style = MaterialTheme.typography.titleLarge)
                    Text(
                        "Scan the secure one-time QR code displayed in your desktop application to pair this companion device.",
                        style = MaterialTheme.typography.bodyMedium
                    )
                    Spacer(modifier = Modifier.height(16.dp))
                    Button(
                        onClick = {
                            if (hasCameraPermission) {
                                viewModel.startScanning()
                            } else {
                                launcher.launch(Manifest.permission.CAMERA)
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Scan Pairing QR Code")
                    }
                }
                is PairingState.Scanning -> {
                    Text("Scanning for QR Code...", style = MaterialTheme.typography.titleMedium)
                    if (!hasCameraPermission) {
                        Text(
                            "Camera permission is required to scan QR codes.",
                            color = MaterialTheme.colorScheme.error
                        )
                        Button(onClick = { launcher.launch(Manifest.permission.CAMERA) }) {
                            Text("Grant Camera Permission")
                        }
                    } else {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(320.dp)
                        ) {
                            QrCameraPreview(
                                modifier = Modifier.fillMaxSize(),
                                onQrDetected = { qrContent ->
                                    viewModel.onQrScanned(qrContent)
                                },
                                onCameraError = { errMsg ->
                                    viewModel.reportScannerError(errMsg)
                                }
                            )
                        }
                    }
                    OutlinedButton(
                        onClick = { viewModel.cancelPairing() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Cancel")
                    }
                }
                is PairingState.ClaimedPendingApproval -> {
                    CircularProgressIndicator()
                    Text("Waiting for PC Approval...", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "A pairing request was sent for device '${currentState.deviceName}'. Please approve the prompt on your desktop app.",
                        style = MaterialTheme.typography.bodyMedium
                    )
                    OutlinedButton(
                        onClick = { viewModel.cancelPairing() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Cancel")
                    }
                }
                is PairingState.ApprovedRedeeming -> {
                    CircularProgressIndicator()
                    Text("Redeeming Secure Token...", style = MaterialTheme.typography.titleMedium)
                }
                is PairingState.Connected -> {
                    Text(
                        "Successfully Paired!",
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.primary
                    )
                    Text("Device ID: ${currentState.deviceId}", style = MaterialTheme.typography.bodyMedium)
                    Spacer(modifier = Modifier.height(16.dp))
                    Button(
                        onClick = { viewModel.unpairDevice() },
                        colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Unpair & Revoke Device")
                    }
                }
                is PairingState.Unpairing -> {
                    CircularProgressIndicator()
                    Text("Revoking Device on Server...", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Requesting server-side credential revocation before clearing local storage.",
                        style = MaterialTheme.typography.bodyMedium
                    )
                }
                is PairingState.PendingRevocation -> {
                    Text(
                        "Server Revocation Pending",
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.error
                    )
                    if (currentState.deviceId.isNotBlank()) {
                        Text("Device ID: ${currentState.deviceId}", style = MaterialTheme.typography.bodyMedium)
                    }
                    Text(currentState.message, style = MaterialTheme.typography.bodyMedium)
                    Spacer(modifier = Modifier.height(8.dp))
                    Button(
                        onClick = { viewModel.retryPendingRevocation() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Retry Server Revocation")
                    }
                    OutlinedButton(
                        onClick = { viewModel.forceClearLocalCredentialsOnly() },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Clear Local Credentials Only")
                    }
                }
                is PairingState.Expired -> {
                    Text(
                        "QR Code Expired",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.error
                    )
                    Text(currentState.message, style = MaterialTheme.typography.bodyMedium)
                    Button(
                        onClick = {
                            if (hasCameraPermission) {
                                viewModel.startScanning()
                            } else {
                                launcher.launch(Manifest.permission.CAMERA)
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Try Again")
                    }
                }
                is PairingState.Rejected -> {
                    Text(
                        "Pairing Rejected",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.error
                    )
                    Text(currentState.message, style = MaterialTheme.typography.bodyMedium)
                    Button(
                        onClick = {
                            if (hasCameraPermission) {
                                viewModel.startScanning()
                            } else {
                                launcher.launch(Manifest.permission.CAMERA)
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Try Again")
                    }
                }
                is PairingState.Error -> {
                    Text(
                        "Pairing Error",
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.error
                    )
                    Text(currentState.message, style = MaterialTheme.typography.bodyMedium)
                    Button(
                        onClick = {
                            if (hasCameraPermission) {
                                viewModel.startScanning()
                            } else {
                                launcher.launch(Manifest.permission.CAMERA)
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text("Try Again")
                    }
                }
            }
        }
    }
}

@Composable
private fun QrCameraPreview(
    modifier: Modifier = Modifier,
    onQrDetected: (String) -> Unit,
    onCameraError: (String) -> Unit
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val currentOnQrDetected by rememberUpdatedState(onQrDetected)
    val currentOnCameraError by rememberUpdatedState(onCameraError)

    val screenDisposed = remember { AtomicBoolean(false) }
    val cameraExecutor = remember { Executors.newSingleThreadExecutor() }
    val barcodeScanner = remember {
        BarcodeScanning.getClient(
            BarcodeScannerOptions.Builder()
                .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
                .build()
        )
    }
    val previewView = remember(context) { PreviewView(context) }

    DisposableEffect(cameraExecutor, barcodeScanner) {
        onDispose {
            screenDisposed.set(true)
            try {
                barcodeScanner.close()
            } catch (_: Exception) {
            }
            cameraExecutor.shutdown()
        }
    }

    DisposableEffect(lifecycleOwner, previewView) {
        var bindingActive = true
        var boundProvider: ProcessCameraProvider? = null
        val cameraProviderFuture = ProcessCameraProvider.getInstance(context)
        val mainExecutor = ContextCompat.getMainExecutor(context)

        cameraProviderFuture.addListener({
            if (!bindingActive || screenDisposed.get()) return@addListener
            try {
                val cameraProvider = cameraProviderFuture.get()
                boundProvider = cameraProvider

                val preview = Preview.Builder().build().also {
                    it.setSurfaceProvider(previewView.surfaceProvider)
                }
                val imageAnalyzer = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .build()
                    .also { analysis ->
                        analysis.setAnalyzer(cameraExecutor) { imageProxy ->
                            processImageProxy(
                                scanner = barcodeScanner,
                                imageProxy = imageProxy,
                                disposed = screenDisposed,
                                onQrDetected = { qr ->
                                    if (bindingActive && !screenDisposed.get()) {
                                        mainExecutor.execute {
                                            if (bindingActive && !screenDisposed.get()) {
                                                currentOnQrDetected(qr)
                                            }
                                        }
                                    }
                                }
                            )
                        }
                    }

                cameraProvider.unbindAll()
                cameraProvider.bindToLifecycle(
                    lifecycleOwner,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    preview,
                    imageAnalyzer
                )
            } catch (_: Exception) {
                if (bindingActive && !screenDisposed.get()) {
                    currentOnCameraError("Unable to initialize camera for QR code scanning.")
                }
            }
        }, mainExecutor)

        onDispose {
            bindingActive = false
            try {
                boundProvider?.unbindAll()
            } catch (_: Exception) {
            }
        }
    }

    AndroidView(
        factory = { previewView },
        modifier = modifier
    )
}

@androidx.annotation.OptIn(ExperimentalGetImage::class)
private fun processImageProxy(
    scanner: BarcodeScanner,
    imageProxy: ImageProxy,
    disposed: AtomicBoolean,
    onQrDetected: (String) -> Unit
) {
    if (disposed.get()) {
        imageProxy.close()
        return
    }
    val mediaImage = imageProxy.image
    if (mediaImage == null) {
        imageProxy.close()
        return
    }
    try {
        val image = InputImage.fromMediaImage(mediaImage, imageProxy.imageInfo.rotationDegrees)
        scanner.process(image)
            .addOnSuccessListener { barcodes ->
                if (disposed.get()) return@addOnSuccessListener
                for (barcode in barcodes) {
                    val rawValue = barcode.rawValue
                    if (!rawValue.isNullOrEmpty()) {
                        onQrDetected(rawValue)
                        break
                    }
                }
            }
            .addOnCompleteListener {
                imageProxy.close()
            }
    } catch (_: Exception) {
        imageProxy.close()
    }
}
