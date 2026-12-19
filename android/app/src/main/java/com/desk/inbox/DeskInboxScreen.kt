package com.desk.inbox

import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import java.io.File
import java.io.IOException
import java.net.SocketTimeoutException
import javax.net.ssl.SSLException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun DeskInboxScreen(
    activity: ComponentActivity,
    secureStore: SecureStore,
    initialConnection: ConnectionConfig?,
    darkTheme: Boolean,
    onThemeChanged: (Boolean) -> Unit,
    colorLauncherIcon: Boolean,
    onLauncherIconChanged: (Boolean) -> Unit,
    onConnectionChanged: (ConnectionConfig) -> Unit,
    onForgetConnection: () -> Unit,
) {
    var connection by remember(initialConnection) { mutableStateOf(initialConnection) }
    var items by remember { mutableStateOf<List<InboxItem>>(emptyList()) }
    var messages by remember { mutableStateOf<List<DeskMessage>>(emptyList()) }
    var messageDraft by remember { mutableStateOf("") }
    var deletingMessageIds by remember { mutableStateOf<Set<String>>(emptySet()) }
    var deletingFileIds by remember { mutableStateOf<Set<String>>(emptySet()) }
    var showMessages by remember { mutableStateOf(false) }
    var isRefreshingMessages by remember { mutableStateOf(false) }
    var isSendingMessage by remember { mutableStateOf(false) }
    var search by remember { mutableStateOf("") }
    var status by remember(initialConnection) {
        mutableStateOf(if (initialConnection == null) "Scan QR on desktop" else "Connecting to Desk…")
    }
    var isBusy by remember { mutableStateOf(false) }
    var isScanning by remember { mutableStateOf(false) }
    var transferCancelable by remember { mutableStateOf(true) }
    var transferProgress by remember { mutableStateOf<TransferProgress?>(null) }
    var activeTransferClient by remember { mutableStateOf<DeskApiClient?>(null) }
    var transferJob by remember { mutableStateOf<Job?>(null) }
    var pendingDownload by remember { mutableStateOf<InboxItem?>(null) }
    var pendingDeletion by remember { mutableStateOf<InboxItem?>(null) }
    var expandedPreviewId by remember { mutableStateOf<String?>(null) }
    var previewContent by remember { mutableStateOf<String?>(null) }
    var previewError by remember { mutableStateOf<String?>(null) }
    var previewLoading by remember { mutableStateOf(false) }
    var previewJob by remember { mutableStateOf<Job?>(null) }
    val scope = rememberCoroutineScope()
    val scanner = remember { GmsBarcodeScanning.getClient(activity) }

    fun launchTransfer(action: String, work: suspend () -> Unit) {
        if (isBusy) return
        isBusy = true
        transferCancelable = true
        transferJob = scope.launch {
            try {
                work()
            } catch (error: CancellationException) {
                status = "Transfer canceled"
                throw error
            } catch (error: Exception) {
                status = transferFailureMessage(action, error)
            } finally {
                activeTransferClient = null
                transferProgress = null
                transferCancelable = true
                isBusy = false
                transferJob = null
            }
        }
    }

    fun reportProgress(client: DeskApiClient, label: String): (Long, Long?) -> Unit = { transferred, total ->
        scope.launch {
            if (activeTransferClient === client && isBusy) {
                transferProgress = TransferProgress(label, transferred, total)
            }
        }
    }

    fun refreshFiles() {
        val activeConnection = connection ?: return
        if (isBusy) return
        isBusy = true
        status = "Refreshing inbox…"
        scope.launch {
            try {
                items = withContext(Dispatchers.IO) {
                    DeskApiClient(activeConnection).listFiles(search)
                }
                status = "Connected · ${items.size} files"
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                status = if (error is SSLException) {
                    "Error: Desk's TLS identity could not be verified"
                } else {
                    "Desk is offline · check the same Wi-Fi"
                }
            } finally {
                isBusy = false
            }
        }
    }

    suspend fun deleteManagedFile(item: InboxItem): Boolean {
        val activeConnection = connection ?: return false
        if (isBusy || item.id in deletingFileIds) return false
        isBusy = true
        deletingFileIds = deletingFileIds + item.id
        status = "Removing ${item.name} from Desk…"
        try {
            withContext(Dispatchers.IO) {
                DeskApiClient(activeConnection).deleteFile(item.id)
            }
            items = items.filterNot { it.id == item.id }
            if (expandedPreviewId == item.id) {
                previewJob?.cancel()
                expandedPreviewId = null
                previewContent = null
                previewError = null
                previewLoading = false
                previewJob = null
            }
            status = "Removed from Desk"
            return true
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            status = deleteFailureMessage(error)
            return false
        } finally {
            deletingFileIds = deletingFileIds - item.id
            isBusy = false
        }
    }

    fun refreshMessages() {
        val activeConnection = connection ?: return
        if (isRefreshingMessages) return
        isRefreshingMessages = true
        scope.launch {
            try {
                messages = withContext(Dispatchers.IO) {
                    DeskApiClient(activeConnection).listMessages()
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                status = messageFailureMessage(error)
            } finally {
                isRefreshingMessages = false
            }
        }
    }

    suspend fun deleteMessage(message: DeskMessage): Boolean {
        val activeConnection = connection ?: return false
        if (message.id in deletingMessageIds) return false
        deletingMessageIds = deletingMessageIds + message.id
        status = "Deleting message…"
        try {
            withContext(Dispatchers.IO) {
                DeskApiClient(activeConnection).deleteMessage(message.id)
            }
            messages = messages.filterNot { it.id == message.id }
            status = "Message deleted"
            return true
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            status = messageDeleteFailureMessage(error)
            return false
        } finally {
            deletingMessageIds = deletingMessageIds - message.id
        }
    }

    fun sendMessage() {
        val activeConnection = connection ?: return
        val text = messageDraft
        if (text.isBlank() || isSendingMessage) return
        isSendingMessage = true
        scope.launch {
            try {
                val sent = withContext(Dispatchers.IO) {
                    DeskApiClient(activeConnection).sendMessage(text)
                }
                messages = (messages + sent).distinctBy(DeskMessage::id).sortedBy(DeskMessage::createdAt)
                messageDraft = ""
                status = "Message sent to Desk"
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                status = messageFailureMessage(error)
            } finally {
                isSendingMessage = false
            }
        }
    }

    fun togglePreview(item: InboxItem) {
        if (expandedPreviewId == item.id) {
            previewJob?.cancel()
            expandedPreviewId = null
            previewContent = null
            previewError = null
            previewLoading = false
            return
        }
        previewJob?.cancel()
        expandedPreviewId = item.id
        previewContent = null
        previewError = null
        val activeConnection = connection
        if (activeConnection == null) {
            previewLoading = false
            previewError = "Pair with Desk to view this file"
            return
        }
        previewLoading = true
        previewJob = scope.launch {
            try {
                val content = withContext(Dispatchers.IO) { DeskApiClient(activeConnection).preview(item) }
                if (expandedPreviewId == item.id) previewContent = content
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (expandedPreviewId == item.id) previewError = previewFailureMessage(error)
            } finally {
                if (expandedPreviewId == item.id) {
                    previewLoading = false
                    previewJob = null
                }
            }
        }
    }

    val downloadLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        val item = pendingDownload
        pendingDownload = null
        val activeConnection = connection
        if (uri != null && item != null && activeConnection != null) {
            launchTransfer("Download") {
                val client = DeskApiClient(activeConnection)
                activeTransferClient = client
                transferProgress = TransferProgress("Downloading ${item.name}", 0, item.size)
                val stagedFile = withContext(Dispatchers.IO) {
                    File.createTempFile("desk-inbox-", ".part", activity.cacheDir)
                }
                try {
                    withContext(Dispatchers.IO) {
                        stagedFile.outputStream().use { output ->
                            client.download(item, output, reportProgress(client, "Downloading ${item.name}"))
                        }
                    }
                    transferCancelable = false
                    transferProgress = TransferProgress("Saving ${item.name}", 0, item.size)
                    withContext(Dispatchers.IO) {
                        stagedFile.inputStream().use { input ->
                            val output = activity.contentResolver.openOutputStream(uri, "w")
                                ?: throw IOException("Could not open the selected save location")
                            output.use { destination ->
                                val buffer = ByteArray(64 * 1024)
                                var transferred = 0L
                                var lastReported = 0L
                                while (true) {
                                    val read = input.read(buffer)
                                    if (read < 0) break
                                    if (read == 0) continue
                                    destination.write(buffer, 0, read)
                                    transferred += read
                                    if (transferred - lastReported >= DeskApiClient.PROGRESS_UPDATE_BYTES || transferred == item.size) {
                                        scope.launch {
                                            if (activeTransferClient === client && isBusy) {
                                                transferProgress = TransferProgress("Saving ${item.name}", transferred, item.size)
                                            }
                                        }
                                        lastReported = transferred
                                    }
                                }
                            }
                        }
                    }
                    status = "Saved to phone · ${item.name}"
                } finally {
                    stagedFile.delete()
                }
            }
        }
    }

    val uploadLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        val activeConnection = connection
        if (uris.isNotEmpty() && activeConnection != null) {
            launchTransfer("Send") {
                uris.forEachIndexed { index, uri ->
                    val document = withContext(Dispatchers.IO) {
                        describeDocument(activity.contentResolver, uri)
                    }
                    val client = DeskApiClient(activeConnection)
                    activeTransferClient = client
                    val label = "Sending ${index + 1}/${uris.size} · ${document.name}"
                    transferProgress = TransferProgress(label, 0, document.size)
                    withContext(Dispatchers.IO) {
                        val source = activity.contentResolver.openInputStream(uri)
                            ?: throw IOException("Could not read the selected file")
                        source.use { input ->
                            client.upload(document.name, input, document.size, reportProgress(client, label))
                        }
                    }
                    status = "Sent ${index + 1}/${uris.size} to Desk"
                }
                transferCancelable = false
                items = withContext(Dispatchers.IO) {
                    DeskApiClient(activeConnection).listFiles(search)
                }
                status = if (uris.size == 1) "Sent to Desk" else "Sent ${uris.size} files to Desk"
            }
        }
    }

    LaunchedEffect(connection) {
        if (connection != null) {
            refreshFiles()
            refreshMessages()
        }
    }

    LaunchedEffect(showMessages, connection) {
        if (showMessages && connection != null) {
            while (true) {
                refreshMessages()
                delay(5_000)
            }
        }
    }

    val statusColor = when {
        status.startsWith("Connected") || status.startsWith("Sent") || status.startsWith("Saved") ||
            status.startsWith("Message deleted") ||
            status.startsWith("Removed") ->
            MaterialTheme.colorScheme.primary
        status.startsWith("Error:") || status.startsWith("Desk is offline") || status.startsWith("Could not") ->
            MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }

    SelectionContainer {
        Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Surface(
                    modifier = Modifier.size(42.dp),
                    shape = RoundedCornerShape(14.dp),
                    color = MaterialTheme.colorScheme.primary.copy(alpha = 0.14f),
                ) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text(
                            "D",
                            color = MaterialTheme.colorScheme.primary,
                            style = MaterialTheme.typography.titleLarge,
                        )
                    }
                }
                Spacer(modifier = Modifier.width(12.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text("Desk", style = MaterialTheme.typography.headlineMedium)
                    Text(
                        "PRIVATE INBOX",
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        style = MaterialTheme.typography.labelSmall,
                    )
                }
                FilledTonalButton(onClick = { onThemeChanged(!darkTheme) }) {
                    Text(if (darkTheme) "Light" else "Dark")
                }
                FilledTonalButton(onClick = { onLauncherIconChanged(!colorLauncherIcon) }) {
                    Text(if (colorLauncherIcon) "Color icon" else "Mono icon")
                }
            }

            Card(
                shape = RoundedCornerShape(22.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("DESKTOP", style = MaterialTheme.typography.labelSmall)
                            Text(
                                status,
                                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                                color = statusColor,
                                style = MaterialTheme.typography.bodyMedium,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (isBusy && transferProgress == null) {
                            CircularProgressIndicator(modifier = Modifier.size(22.dp), strokeWidth = 2.dp)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = {
                                isScanning = true
                                status = "Opening QR scanner…"
                                try {
                                    scanner.startScan()
                                        .addOnSuccessListener { barcode ->
                                            isScanning = false
                                            val rawValue = barcode.rawValue
                                            if (rawValue == null) {
                                                status = "Error: QR has no pairing details"
                                                return@addOnSuccessListener
                                            }
                                            val payload = try {
                                                PairingQrParser.parse(rawValue)
                                            } catch (_: Exception) {
                                                status = "Error: QR is invalid or expired"
                                                return@addOnSuccessListener
                                            }
                                            isBusy = true
                                            status = "Pairing securely…"
                                            scope.launch {
                                                try {
                                                    val paired = withContext(Dispatchers.IO) {
                                                        DeskApiClient.pair(payload, Build.MODEL).also(secureStore::save)
                                                    }
                                                    connection = paired
                                                    onConnectionChanged(paired)
                                                    items = withContext(Dispatchers.IO) {
                                                        DeskApiClient(paired).listFiles(search)
                                                    }
                                                    messages = withContext(Dispatchers.IO) {
                                                        DeskApiClient(paired).listMessages()
                                                    }
                                                    status = "Connected · ${items.size} files"
                                                } catch (error: Exception) {
                                                    if (error is CancellationException) throw error
                                                    status = PairingFailureMessage.from(error)
                                                } finally {
                                                    isBusy = false
                                                }
                                            }
                                        }
                                        .addOnCanceledListener {
                                            isScanning = false
                                            status = "QR scan canceled"
                                        }
                                        .addOnFailureListener {
                                            isScanning = false
                                            status = "Error: QR scanner unavailable · update Google Play services"
                                        }
                                } catch (_: Exception) {
                                    isScanning = false
                                    status = "Error: QR scanner unavailable · update Google Play services"
                                }
                            },
                            enabled = !isBusy && !isScanning,
                        ) {
                            Text(if (isScanning) "Scanning…" else if (connection == null) "Scan pairing QR" else "Pair another")
                        }
                        if (connection != null) {
                                    TextButton(
                                onClick = {
                                    secureStore.clear()
                                    connection = null
                                    items = emptyList()
                                    status = "Scan QR on desktop"
                                    onForgetConnection()
                                },
                                enabled = !isBusy,
                            ) {
                                Text("Forget")
                            }
                        }
                    }
                }
            }

            transferProgress?.let { progress ->
                Card(
                    shape = RoundedCornerShape(18.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                ) {
                    Column(
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                progress.label,
                                modifier = Modifier.weight(1f),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.bodyMedium,
                            )
                            TextButton(
                                onClick = {
                                    activeTransferClient?.cancelTransfer()
                                    transferJob?.cancel()
                                },
                                enabled = transferCancelable,
                            ) {
                                Text("Cancel")
                            }
                        }
                        val fraction = progress.fraction()
                        if (fraction == null) {
                            LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                        } else {
                            LinearProgressIndicator(
                                progress = { fraction },
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        Text(
                            progress.sizeLabel(),
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
            }

            if (connection == null) {
                Card(
                    modifier = Modifier.weight(1f).fillMaxWidth(),
                    shape = RoundedCornerShape(22.dp),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer),
                ) {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("Scan the QR shown in Desk to pair this phone.")
                    }
                }
            } else {
                if (!showMessages) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedTextField(
                            value = search,
                            onValueChange = { search = it.take(256) },
                            modifier = Modifier.weight(1f),
                            label = { Text("Search files") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Search),
                            keyboardActions = KeyboardActions(onSearch = { refreshFiles() }),
                        )
                        TextButton(onClick = { refreshFiles() }, enabled = !isBusy) {
                            Text("Refresh")
                        }
                    }

                    Button(
                        onClick = { uploadLauncher.launch(arrayOf("*/*")) },
                        modifier = Modifier.fillMaxWidth(),
                        enabled = !isBusy,
                    ) {
                        Text("Send files to desktop")
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(if (showMessages) "MESSAGES" else "INBOX", style = MaterialTheme.typography.titleSmall)
                    Spacer(modifier = Modifier.weight(1f))
                    if (!showMessages) {
                        Text("${items.size}", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    TextButton(
                        onClick = {
                            showMessages = !showMessages
                            if (showMessages) refreshMessages()
                        },
                    ) {
                        Text(if (showMessages) "Files" else "Messages (${messages.size})")
                    }
                    if (showMessages) {
                        TextButton(onClick = { refreshMessages() }) { Text("Refresh") }
                    }
                }

                if (showMessages) {
                    Card(
                        modifier = Modifier.weight(1f).fillMaxWidth(),
                        shape = RoundedCornerShape(22.dp),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer),
                    ) {
                        Column(modifier = Modifier.fillMaxSize().padding(12.dp)) {
                            if (messages.isEmpty()) {
                                Box(modifier = Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                                    Text("No messages yet")
                                }
                            } else {
                                LazyColumn(
                                    modifier = Modifier.weight(1f).fillMaxWidth(),
                                    verticalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    items(messages, key = DeskMessage::id) { message ->
                                        SwipeableMessageRow(
                                            message = message,
                                            isOwnMessage = message.sender == "phone",
                                            isDeleting = message.id in deletingMessageIds,
                                            onDelete = { deleteMessage(message) },
                                            onMessageActionDelete = { scope.launch { deleteMessage(message) } },
                                        )
                                    }
                                }
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                OutlinedTextField(
                                    value = messageDraft,
                                    onValueChange = { messageDraft = it },
                                    modifier = Modifier.weight(1f),
                                    label = { Text("Message") },
                                    maxLines = 4,
                                    keyboardOptions = KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Send),
                                    keyboardActions = KeyboardActions(onSend = { sendMessage() }),
                                )
                                Button(
                                    onClick = { sendMessage() },
                                    enabled = messageDraft.isNotBlank() && !isSendingMessage,
                                ) {
                                    Text(if (isSendingMessage) "Sending" else "Send")
                                }
                            }
                        }
                    }
                } else if (isBusy && items.isEmpty() && transferProgress == null) {
                    Box(modifier = Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator()
                    }
                } else if (items.isEmpty()) {
                    Card(
                        modifier = Modifier.weight(1f).fillMaxWidth(),
                        shape = RoundedCornerShape(22.dp),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer),
                    ) {
                        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                            Text("No files yet")
                        }
                    }
                } else {
                    LazyColumn(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        items(items, key = InboxItem::id) { item ->
                            SwipeToDeleteRow(
                                isDeleting = item.id in deletingFileIds,
                                gesturesEnabled = !isBusy,
                                onDelete = { deleteManagedFile(item) },
                            ) { isDeleting ->
                                var showActions by remember(item.id) { mutableStateOf(false) }
                                Box(modifier = Modifier.fillMaxWidth()) {
                                    Card(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .combinedClickable(
                                                enabled = !isBusy,
                                                onClick = {},
                                                onLongClick = { showActions = true },
                                                onLongClickLabel = "File actions",
                                            ),
                                        shape = RoundedCornerShape(18.dp),
                                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer),
                                    ) {
                                        Column(
                                            modifier = Modifier.fillMaxWidth().padding(12.dp),
                                            verticalArrangement = Arrangement.spacedBy(8.dp),
                                        ) {
                                            if (isDeleting) {
                                                Row(
                                                    verticalAlignment = Alignment.CenterVertically,
                                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                                ) {
                                                    CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                                                    Text("Deleting…", style = MaterialTheme.typography.bodySmall)
                                                }
                                            }
                                            Row(verticalAlignment = Alignment.CenterVertically) {
                                                Column(modifier = Modifier.weight(1f)) {
                                                    Text(
                                                        item.name,
                                                        maxLines = 1,
                                                        overflow = TextOverflow.Ellipsis,
                                                        style = MaterialTheme.typography.titleSmall,
                                                    )
                                                    Text(
                                                        "${formatSize(item.size)} · ${item.mimeType}",
                                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                                        style = MaterialTheme.typography.bodySmall,
                                                    )
                                                }
                                                if (supportsTextPreview(item.name)) {
                                                    TextButton(onClick = { togglePreview(item) }) {
                                                        Text(if (expandedPreviewId == item.id) "Collapse" else "Preview")
                                                    }
                                                }
                                                TextButton(
                                                    onClick = {
                                                        pendingDownload = item
                                                        downloadLauncher.launch(safeSaveName(item.name))
                                                    },
                                                    enabled = !isBusy,
                                                ) {
                                                    Text("Download")
                                                }
                                            }
                                            Row(
                                                modifier = Modifier.fillMaxWidth(),
                                                horizontalArrangement = Arrangement.End,
                                            ) {
                                                TextButton(
                                                    onClick = { pendingDeletion = item },
                                                    enabled = !isBusy,
                                                ) {
                                                    Text("Delete from Desk", color = MaterialTheme.colorScheme.error)
                                                }
                                            }
                                            if (expandedPreviewId == item.id) {
                                                when {
                                                    previewLoading -> Row(
                                                        verticalAlignment = Alignment.CenterVertically,
                                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                                    ) {
                                                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                                                        Text("Loading preview", style = MaterialTheme.typography.bodySmall)
                                                    }
                                                    previewError != null -> Text(
                                                        previewError.orEmpty(),
                                                        color = MaterialTheme.colorScheme.error,
                                                        style = MaterialTheme.typography.bodySmall,
                                                    )
                                                    previewContent != null -> Box(
                                                        modifier = Modifier
                                                            .fillMaxWidth()
                                                            .heightIn(max = 300.dp)
                                                            .verticalScroll(rememberScrollState())
                                                            .padding(horizontal = 8.dp),
                                                    ) {
                                                        Text(
                                                            previewContent.orEmpty(),
                                                            style = MaterialTheme.typography.bodySmall,
                                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                                        )
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    DropdownMenu(
                                        expanded = showActions,
                                        onDismissRequest = { showActions = false },
                                    ) {
                                        DropdownMenuItem(
                                            text = { Text("Delete from Desk", color = MaterialTheme.colorScheme.error) },
                                            onClick = {
                                                showActions = false
                                                pendingDeletion = item
                                            },
                                            enabled = !isBusy,
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
                pendingDeletion?.let { item ->
                    AlertDialog(
                        onDismissRequest = { if (!isBusy) pendingDeletion = null },
                        title = { Text("Delete from Desk?") },
                        text = {
                            Text(
                                "${item.name} will be removed from the managed files on your computer. " +
                                    "It does not delete the original file or copies saved on your phone.",
                            )
                        },
                        confirmButton = {
                            TextButton(
                                onClick = {
                                    pendingDeletion = null
                                    scope.launch { deleteManagedFile(item) }
                                },
                                enabled = !isBusy,
                            ) {
                                Text("Delete", color = MaterialTheme.colorScheme.error)
                            }
                        },
                        dismissButton = {
                            TextButton(
                                onClick = { pendingDeletion = null },
                                enabled = !isBusy,
                            ) {
                                Text("Cancel")
                            }
                        },
                    )
                }
            }
            }
        }
    }
}

@Composable
private fun SwipeableMessageRow(
    message: DeskMessage,
    isOwnMessage: Boolean,
    isDeleting: Boolean,
    onDelete: suspend () -> Boolean,
    onMessageActionDelete: () -> Unit,
) {
    SwipeToDeleteRow(isDeleting = isDeleting, onDelete = onDelete) { deleting ->
        MessageBubble(
            message = message,
            isOwnMessage = isOwnMessage,
            isDeleting = deleting,
            onDelete = onMessageActionDelete,
        )
    }
}

@Composable
private fun SwipeToDeleteRow(
    isDeleting: Boolean,
    gesturesEnabled: Boolean = !isDeleting,
    onDelete: suspend () -> Boolean,
    content: @Composable (Boolean) -> Unit,
) {
    val dismissState = rememberSwipeToDismissBoxState()
    LaunchedEffect(dismissState.currentValue) {
        if (dismissState.currentValue != SwipeToDismissBoxValue.Settled && !isDeleting) {
            val deleted = try {
                onDelete()
            } catch (error: CancellationException) {
                dismissState.reset()
                throw error
            }
            if (!deleted) dismissState.reset()
        }
    }

    SwipeToDismissBox(
        state = dismissState,
        enableDismissFromStartToEnd = true,
        enableDismissFromEndToStart = true,
        gesturesEnabled = gesturesEnabled,
        backgroundContent = {
            Box(modifier = Modifier.fillMaxSize()) {
                if (isDeleting) {
                    val alignment = when (dismissState.dismissDirection) {
                        SwipeToDismissBoxValue.StartToEnd -> Alignment.CenterStart
                        SwipeToDismissBoxValue.EndToStart -> Alignment.CenterEnd
                        SwipeToDismissBoxValue.Settled -> Alignment.CenterEnd
                    }
                    Row(
                        modifier = Modifier.align(alignment).padding(horizontal = 18.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                        Text("Deleting…")
                    }
                }
            }
        },
        content = { content(isDeleting) },
    )
}

@Composable
private fun MessageBubble(
    message: DeskMessage,
    isOwnMessage: Boolean,
    isDeleting: Boolean,
    onDelete: () -> Unit,
) {
    var showActions by remember(message.id) { mutableStateOf(false) }
    val messageDescription = message.text.lineSequence().first().trim().take(40).ifBlank { "message" }
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (isOwnMessage) Arrangement.End else Arrangement.Start,
    ) {
        Box(modifier = Modifier.fillMaxWidth(0.88f)) {
            Card(
                shape = RoundedCornerShape(18.dp),
                colors = CardDefaults.cardColors(
                    containerColor = if (isOwnMessage) {
                        MaterialTheme.colorScheme.primary.copy(alpha = 0.16f)
                    } else {
                        MaterialTheme.colorScheme.surface
                    },
                ),
            ) {
                Column(modifier = Modifier.padding(start = 14.dp, end = 8.dp, top = 10.dp, bottom = 10.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            if (isOwnMessage) "You" else "Desk",
                            modifier = Modifier.weight(1f),
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.labelSmall,
                        )
                        Box(
                            modifier = Modifier
                                .size(48.dp)
                                .combinedClickable(
                                    onClick = { showActions = true },
                                    onClickLabel = "Message actions",
                                    onLongClick = { showActions = true },
                                    onLongClickLabel = "Message actions",
                                )
                                .semantics {
                                    contentDescription = "Actions for ${if (isOwnMessage) "your" else "Desk"} message: $messageDescription"
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text("⋮", style = MaterialTheme.typography.titleMedium)
                        }
                    }
                    if (isDeleting) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                            Text("Deleting…", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Text(message.text, style = MaterialTheme.typography.bodyMedium)
                }
            }
            DropdownMenu(expanded = showActions, onDismissRequest = { showActions = false }) {
                DropdownMenuItem(
                    text = { Text("Delete message", color = MaterialTheme.colorScheme.error) },
                    onClick = {
                        showActions = false
                        onDelete()
                    },
                    enabled = !isDeleting,
                )
            }
        }
    }
}

private data class TransferProgress(val label: String, val transferred: Long, val total: Long?) {
    fun fraction(): Float? = when {
        total == null -> null
        total == 0L -> 1f
        else -> (transferred.toFloat() / total).coerceIn(0f, 1f)
    }

    fun sizeLabel(): String = total?.let { "${formatSize(transferred)} / ${formatSize(it)}" }
        ?: "${formatSize(transferred)} sent"
}

private data class SelectedDocument(val name: String, val size: Long?)

private fun describeDocument(resolver: android.content.ContentResolver, uri: Uri): SelectedDocument {
    resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
        ?.use { cursor ->
            if (cursor.moveToFirst()) {
                val nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                val name = if (nameIndex >= 0) cursor.getString(nameIndex) else null
                val size = if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) cursor.getLong(sizeIndex) else -1L
                return SelectedDocument(name?.takeIf(String::isNotBlank) ?: "upload.bin", size.takeIf { it >= 0 })
            }
        }
    return SelectedDocument(uri.lastPathSegment?.substringAfterLast('/')?.takeIf(String::isNotBlank) ?: "upload.bin", null)
}

private fun transferFailureMessage(action: String, error: Exception): String {
    val detail = when (error) {
        is ApiException -> when (error.statusCode) {
            401 -> "device access was revoked; pair again"
            404 -> "file is no longer available"
            413 -> "file exceeds Desk's 100 MiB limit"
            429 -> "Desk is busy; wait and retry"
            else -> "Desk returned HTTP ${error.statusCode}"
        }
        is SSLException -> "Desk's TLS identity could not be verified"
        is SocketTimeoutException -> "Desk did not respond; check the shared Wi-Fi"
        else -> "check the connection and try again"
    }
    return "Error: $action failed · $detail"
}

private fun previewFailureMessage(error: Exception): String = when {
    error is ApiException && error.statusCode == 401 -> "Desk access was revoked; pair again"
    error is ApiException && error.statusCode == 404 -> "File is no longer available"
    error is ApiException && error.statusCode == 413 -> "Preview is limited to 256 KiB; download this file for full content"
    error is ApiException && error.statusCode == 415 -> "Only valid UTF-8 .txt and .md files can be previewed"
    error is SSLException -> "Desk's TLS identity could not be verified"
    error is SocketTimeoutException -> "Preview timed out; check the shared Wi-Fi"
    else -> "Preview unavailable; check the connection and retry"
}

private fun deleteFailureMessage(error: Exception): String = when {
    error is ApiException && error.statusCode == 401 -> "Error: Desk access was revoked; pair again"
    error is ApiException && error.statusCode == 404 -> "Error: File is no longer available; refresh the inbox"
    error is SSLException -> "Error: Desk's TLS identity could not be verified"
    error is SocketTimeoutException -> "Error: Delete timed out; refresh to check the file status"
    else -> "Error: Could not remove the file from Desk; check the connection and retry"
}

private fun messageFailureMessage(error: Exception): String = when {
    error is ApiException && error.statusCode == 401 -> "Desk access was revoked; pair again"
    error is ApiException && error.statusCode == 413 -> "Message is larger than the 16 KiB limit"
    error is SSLException -> "Desk's TLS identity could not be verified"
    error is SocketTimeoutException -> "Message sync timed out; check the shared Wi-Fi"
    else -> "Message sync failed; check the connection and retry"
}

private fun messageDeleteFailureMessage(error: Exception): String = when {
    error is ApiException && error.statusCode == 401 -> "Error: Desk access was revoked; pair again"
    error is ApiException && error.statusCode == 404 -> "Error: Message is no longer available; refresh messages"
    error is SSLException -> "Error: Desk's TLS identity could not be verified"
    error is SocketTimeoutException -> "Error: Delete timed out; refresh messages to check the status"
    else -> "Error: Could not delete the message; check the connection and retry"
}

private fun safeSaveName(value: String): String = value
    .substringAfterLast('/')
    .substringAfterLast('\\')
    .filter { it.code >= 32 && it.code != 127 && it != '\r' && it != '\n' }
    .take(255)
    .ifBlank { "download" }

private fun formatSize(bytes: Long): String {
    if (bytes < 1024) return "$bytes B"
    val units = listOf("KiB", "MiB", "GiB", "TiB")
    var size = bytes.toDouble()
    var unitIndex = -1
    while (size >= 1024 && unitIndex < units.lastIndex) {
        size /= 1024
        unitIndex++
    }
    return "%.1f %s".format(size, units[unitIndex])
}
