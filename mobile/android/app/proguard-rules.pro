# Add targeted rules when integrating libraries that require reflection.

# The wake word's native library reads these classes' fields and methods by name.
-keep class com.k2fsa.sherpa.onnx.** { *; }
