const cameraModule = require("LensStudio:CameraModule");

// REPLACE THIS with your computer's local Wi-Fi IP address
const WEBSOCKET_URL = "ws://192.168.X.X:8765"; 

// 1. Configure the Camera Request
let cameraRequest = cameraModule.createCameraRequest();
cameraRequest.cameraId = cameraModule.CameraId.Default_Color;
// Keep the dimension relatively small (e.g., 512 or 720) to maintain a stable framerate over Wi-Fi
cameraRequest.imageSmallerDimension = 512; 

let cameraTexture = cameraModule.requestCamera(cameraRequest);

// 2. Connect the WebSocket
let ws = new WebSocket(WEBSOCKET_URL);

ws.onopen = function() {
    print("Successfully connected to Python WebSocket Server!");
};

ws.onerror = function(error) {
    print("WebSocket Error. Check your IP, port, and network connection.");
};

// 3. Intercept every new frame, compress it, and send it
cameraTexture.control.onNewFrame.add(() => {
    // Check if the WebSocket is OPEN (readyState === 1)
    if (ws.readyState === 1) {
        // Compress the frame to JPEG. The '0.5' is the quality ratio (0.0 to 1.0). 
        // Adjust this depending on your network latency.
        Base64.encodeJpeg(cameraTexture, 0.5, function(base64String) {
            ws.send(base64String);
        });
    }
});