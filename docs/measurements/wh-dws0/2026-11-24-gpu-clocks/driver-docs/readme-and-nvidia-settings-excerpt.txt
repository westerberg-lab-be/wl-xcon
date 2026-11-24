"Standby" or "Suspend to RAM") and S4 (also known as "Hibernate", "Suspend to
Disk" or "SWSUSP"). Power management is system-specific and is dependent upon
all the components in the system; some systems may be more problematic than
other systems.

Most recent notebook NVIDIA GPUs also support PowerMizer, which monitors
application work load to adjust system parameters to deliver the optimal
balance of performance and battery life. However, PowerMizer is only enabled
by default on some notebooks. Please see the known issues below for more
details.


15C. HOTKEY SWITCHING OF DISPLAY DEVICES
DESCRIPTION
       The nvidia-settings utility is a tool for configuring the NVIDIA graphics driver.  It operates by communicating with the NVIDIA X driver, querying and updating state as appropriate.  This com‐
       munication is done via the NV-CONTROL, GLX, XVideo, and RandR X extensions.

