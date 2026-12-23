#ifndef SERIALCONFIG_H
#define SERIALCONFIG_H

// Settings over the USB cable (-D SERIAL_CONFIG=1), so a miner can be set up
// from the computer it is plugged into, without its setup Wi-Fi: this is what
// tools/nmcyd.py talks to. The protocol is described in serialConfig.cpp.
#ifdef SERIAL_CONFIG
#define SERIAL_CONFIG_RXBUF 1024
void serialConfigSetupStart(); // commands answered while setup() waits for a Wi-Fi or in its portal
void serialConfigSetupEnd();   // ... and from loop() afterwards
void serialConfigProcess();    // call from loop()
#endif

#endif // SERIALCONFIG_H
