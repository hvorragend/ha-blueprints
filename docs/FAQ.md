{% raw %}
# ❓ Cover Control Automation (CCA) - Frequently Asked Questions

This comprehensive FAQ covers the most common questions about Cover Control Automation. Looking for the full reference of every blueprint input? See the [📖 CCA Handbook](https://hvorragend.github.io/ha-blueprints/handbook/). For additional support, visit the [CCA Community Thread](https://community.home-assistant.io/t/cover-control-automation-cca-a-comprehensive-and-highly-configurable-roller-blind-blueprint/680539), check out the [Trace Analyzer](https://hvorragend.github.io/ha-blueprints/trace-analyzer/) for debugging, or report issues on [GitHub](https://github.com/hvorragend/ha-blueprints/issues).

---

## 📑 Table of Contents

1. [General Questions](#general-questions)
2. [Installation & Requirements](#installation--requirements)
   - [Can I define CCA automations in YAML packages instead of automations.yaml?](#q-can-i-define-cca-automations-in-yaml-packages-instead-of-automationsyaml)
3. [Configuration Basics](#configuration-basics)
4. [Time & Schedule Control](#time--schedule-control)
5. [Position Settings](#position-settings)
6. [Cover Types (Blinds vs. Awnings)](#cover-types-blinds-vs-awnings)
   - [How do I retract my awning in the evening based on sun elevation?](#q-how-do-i-retract-my-awning-in-the-evening-based-on-sun-elevation)
7. [Sun Shading & Sun Protection](#sun-shading--sun-protection)
   - [Why do the slats keep closing in the evening after the sun has left the azimuth range?](#q-why-do-the-slats-keep-closing-in-the-evening-after-the-sun-has-left-the-azimuth-range)
   - [Why does my cover stay in the shading position after sun shading ends?](#q-why-does-my-cover-stay-in-the-shading-position-after-sun-shading-ends)
8. [Ventilation & Contact Sensors](#ventilation--contact-sensors)
   - [Which window sensor has higher priority — opened or tilted?](#q-which-window-sensor-has-higher-priority--opened-or-tilted)
9. [Manual Override & Detection](#manual-override--detection)
10. [Resident Mode](#resident-mode)
    - [How do I set up CCA for a vacation (nobody home)?](#q-how-do-i-set-up-cca-for-a-vacation-nobody-home)
11. [Force Functions & Emergency Control](#force-functions--emergency-control)
    - [What is Force Pause and how is it different from a global condition?](#q-what-is-force-pause-and-how-is-it-different-from-a-global-condition)
12. [Cover Status Helper](#cover-status-helper)
    - [What happens after a restart or when a sensor drops out?](#q-what-happens-after-a-restart-or-when-a-sensor-drops-out)
13. [Troubleshooting](#troubleshooting)
14. [Advanced Features](#advanced-features)
15. [Support & Debugging](#support--debugging)

---

## General Questions

### Q: What is Cover Control Automation (CCA)?

**A:** CCA is a comprehensive Home Assistant blueprint that automatically manages window coverings (roller shutters, blinds, awnings) based on time, sun position, weather conditions, and your preferences. It largely eliminates the need for manual adjustments.

---

### Q: Can I automate multiple covers with one automation?

**A:** Create **one automation per cover** for reliable results. While cover groups are technically possible, position detection becomes inaccurate when covers are at different positions simultaneously.

**Why one automation per cover?**
- Accurate position detection
- Individual manual override tracking
- Proper helper status management
- Easier debugging and troubleshooting

**Example:** If one cover in a group is at 100% and another at 0%, the group shows 50% - making position detection unreliable.

---

### Q: Can I use a cover group?

**A:** In principle, you can use a group here.
But please note that there are problems with position detection for a group of covers!
For example, one cover may be at position 100% and the other cover at position 0%.
This results in a wrong group-value of 50%.

My clear recommendation is to create **one automation for each cover**.

---

### Q: What are the main benefits of using CCA?

**A:** 
- ✅ **Intelligent automation** - Adapts to sun position, weather, and your routines
- ✅ **Manual override respect** - Recognizes and respects your manual adjustments
- ✅ **Lockout protection** - Won't close covers on open windows
- ✅ **Force functions** - Emergency control for rain, wind, frost protection
- ✅ **Extensive customization** - Fine-tune every aspect to your needs
- ✅ **Active development** - Regular updates based on community feedback

---

### Q: Can I trigger CCA manually?

**A:** ⚠️ **Not directly** - The automation runs on time triggers and sensor changes. However, force triggers allow manual override of automatic behavior when needed.

**Why not manual triggering?**
- CCA is event-driven (time, sensors, calendar)
- Manual "Run" button will not produce expected behavior
- Use force functions for manual control instead

---

## Installation & Requirements

### Q: What are the minimum requirements for using CCA?

**A:** 
- **Cover/shutter** must have a `current_position` attribute (or alternative position source)
- **Home Assistant** version **2025.4.0** or newer
- **Sun integration** (`sun.sun`) enabled and working correctly (for sun-based features)
- **Accurate location** - Correct latitude/longitude in Home Assistant configuration

---

### Q: Is the Helper mandatory for all features?

**A:** The helper is **required** for sun shading and ventilation features. Time-based opening/closing works with basic position detection alone, but you lose:
- Manual override protection
- Advanced state tracking
- Persistent status across restarts
- Ventilation mode functionality
- Sun shading capabilities

**How to create a helper:**
1. Go to Settings → Devices & Services → Helpers
2. Click "Create Helper" → Text
3. Set **Maximum length: 254 characters** (NOT the default 100!)
4. Name it (e.g., "CCA Status - Living Room")

---

### Q: Do I need special hardware or integrations?

**A:** No special hardware required! CCA works with:
- Any Home Assistant-integrated cover with position feedback
- Standard binary sensors (window contacts, motion sensors)
- Weather integrations (for forecast-based shading)
- Optional: Brightness sensors, temperature sensors

---

### Q: How do I install CCA?

**A:**
1. Click the import button in the [forum thread](https://community.home-assistant.io/t/cover-control-automation-cca-a-comprehensive-and-highly-configurable-roller-blind-blueprint/680539) or use this URL:
   ```
   https://github.com/hvorragend/ha-blueprints/blob/main/blueprints/automation/cover_control_automation.yaml
   ```
2. Go to Settings → Automations & Scenes → Blueprints
3. The blueprint should appear automatically
4. Create a new automation using the CCA blueprint

---

### Q: Can I define CCA automations in YAML packages instead of automations.yaml?

**A:** The automation will **run** fine from a package, but **do not open it in the UI editor** — the page will load forever and Home Assistant becomes very unresponsive. Keep CCA automations in `automations.yaml` (or create them via the UI) instead.

**Why this happens** (Home Assistant behavior, not a CCA bug):
- The UI editor can only edit automations stored in `automations.yaml`. For any other location (packages, `!include`d files), it falls back to a read-only view based on the entity's `raw_config`.
- For blueprint automations, Home Assistant stores `raw_config` as the **fully expanded** blueprint — not your small `use_blueprint:` block.
- Since the expanded config no longer contains `use_blueprint`, the frontend renders the manual visual editor for the entire expanded automation instead of the compact blueprint input form.

With small blueprints this is unnoticeable, but CCA expands to thousands of YAML lines with deeply nested logic — rendering and validating all of that freezes the page.

**Recommendation:** Store CCA automations in `automations.yaml`. If you want to organize many automations, use labels, categories, or areas in the UI — packages would disable UI editing for automations anyway.

---

## Configuration Basics

### Q: How do I set up the basic position settings?

**A:** For **Blinds/Roller Shutters** (Standard):
```yaml
Cover Type: Blind / Roller Shutter
Open Position: 100%      # Fully up
Shading Position: 25%    # Partially down for sun protection
Ventilate Position: 30%  # Slightly down for air flow
Close Position: 0%       # Fully down
Position Tolerance: 5%   # Acceptable variance
```

For **Awnings/Sunshades** (Inverted):
```yaml
Cover Type: Awning / Sunshade
Open Position: 0%        # Retracted
Shading Position: 75%    # Extended for sun protection
Close Position: 100%     # Fully extended
```

---

### Q: What are the important configuration rules?

**A:** 

**Time Settings:**
- `time_up_early` must not be later than `time_up_late`
- `time_up_early_non_workday` must not be later than `time_up_late_non_workday`
- `time_down_early` must not be later than `time_down_late`
- `time_down_early_non_workday` must not be later than `time_down_late_non_workday`
- ✅ **Identical Early/Late times are valid and fully supported**: the cover then moves exactly once, at that fixed time (the internal Late trigger disables itself to avoid double-firing). This is the recommended setup for pure fixed-time schedules without Brightness/Sun sensors — an Early-to-Late *window* only matters when sensor triggers are supposed to fire inside it

**Position Values (for Blinds):**
- `open_position` > `shading_position` > `ventilate_position` > `close_position`
- All positions must be unique (considering tolerance)
- Example: 100% > 25% > 30% > 0%

**Position Values (for Awnings):**
- `close_position` > `shading_position` > `open_position`
- Example: 100% > 75% > 0%

**Shading Thresholds:**
- `shading_azimuth_start` < `shading_azimuth_end`
- `shading_elevation_min` < `shading_elevation_max`
- `shading_sun_brightness_start` > `shading_sun_brightness_end`

**Binary Sensors:**
- `resident_sensor` must be on/off/true/false (binary)
- Contact sensors must be binary sensors

---

### Q: Where do I enable/disable individual features (opening, closing, shading, ventilation)?

**A:** All feature toggles are centralized in the **Automation Options** section (parameter `auto_options`).

Instead of hunting through multiple sections, a single checklist controls what CCA manages:

```yaml
auto_options:
  - auto_up_enabled          # Morning opening
  - auto_down_enabled        # Evening closing
  - time_control_enabled     # Early/Late time windows
  - auto_brightness_enabled  # Brightness-based opening/closing
  - auto_sun_enabled         # Sun elevation-based opening/closing
  - auto_ventilate_enabled   # Ventilation mode
  - auto_shading_enabled     # Sun protection / shading
```

**Time control:** The **⏲️ Time Control** checkbox (`time_control_enabled`) is the single authoritative switch for the Early/Late time windows. Unchecking it disables all time windows (pure sensor control — no guaranteed *Late* safety net). The **Time Control Type** dropdown only selects *how* the windows are defined (time fields or calendar) and is ignored while time control is off. The legacy selector value `time_control: time_control_disabled` is obsolete and no longer evaluated.

**⚠️ Breaking change (2026.07.12):** Configurations created **before** the options consolidation (~2026.05) do not contain `time_control_enabled` in `auto_options` — after updating the blueprint, their time control is **disabled** until you open the automation, check **⏲️ Time Control**, and save. Configurations created after ~2026.05 are unaffected (the checkbox is part of the defaults). Old configurations that had chosen `time_control: time_control_disabled` stay disabled, exactly as originally configured.

**How the breakage shows up:** With **pure time/calendar control**, the covers simply **stop opening/closing**. With a **hybrid setup (time + Brightness or Sun Elevation)**, the opposite happens: the sensor triggers keep firing but lose their time fence — the covers **open too early in the morning** (e.g. around sunrise, when the sun/brightness threshold is crossed, instead of waiting for the configured earliest time) and can **close too late in the evening**. If your covers suddenly move at unusual times after updating, check the **⏲️ Time Control** checkbox and re-save the automation (see [#595](https://github.com/hvorragend/ha-blueprints/issues/595)).

**"I checked ⏲️ Time Control and it still does not open/close"** — work through this checklist:

1. It must be the **checkbox** in the **👉 What should CCA control?** list — not the **Time Control Type** dropdown. The dropdown only picks the source (time fields vs. calendar) and does nothing while the checkbox is off.
2. **Time Control Type** must be **"✏️ Use the time input fields"** (`time_control_input`) for fixed times. A leftover legacy value `time_control_disabled` selects *no* time source even with the checkbox on — the [validator](https://hvorragend.github.io/ha-blueprints/validator/) flags this.
3. **Save the automation in the UI** (or reload automations if you edited the YAML file directly) — trigger switches are only re-evaluated when the automation reloads.
4. A common trap: the update to a version with the new checkbox does **not** mean you should *uncheck* it because you "don't use sensors". The opposite is true — **for a pure fixed-time schedule the Early/Late time fields are the only trigger**, and they only exist while ⏲️ Time Control is checked. "Just close at 22:00" = ⏲️ Time Control ON + *Drive down early* = 22:00.
5. Then run the automation **manually once** with **✔️ Check Configuration** enabled — a configuration without any opening/closing trigger source is reported in the log by name.
6. Deprecated keys that the validator flags in your YAML (from older CCA versions) are **ignored by the automation and do no harm** — they cannot cause this problem; delete them at your leisure.

**Backward compatibility:**
- The `brightness_sun_operator` parameter (AND/OR link between brightness and sun conditions) has moved to this section as well. Its value is preserved; only the UI location changed.

---

### Q: What is Drive Time and how should I configure it?

**A:** **Drive Time** is the duration your cover needs to move from fully closed to fully open (or vice versa).

**How to configure:**
1. Manually time how long your cover takes to move completely
2. Round up slightly (add 5-10 seconds buffer)
3. Default: 90 seconds

**Why it matters:**
- Used to recognize manual control vs. automation-triggered movement
- Prevents CCA from reacting to its own commands
- Too short: Manual changes might be missed
- Too long: Response to manual changes is delayed

**Recommendation:** Rather round up than be too precise!

---

### Q: Can I use CCA with covers that don't have current_position?

**A:** Yes! Since version 2025.12.22, CCA supports alternative position sources:

**Position Source Options:**
1. **Standard `current_position`** (default) - Most covers use this
2. **Alternative `position` attribute** - Some integrations use this instead
3. **Custom position sensor** - Use any external sensor

**When to use alternatives:**
- Your cover doesn't show positions in CCA
- Manual changes aren't detected properly
- You have custom position tracking sensors
- Non-standard cover integrations

**Configuration:** Navigate to "Cover Position Settings" → "Position Source Type"

---

### Q: Why is my automation not working even though all conditions are met?

**A:** Common causes:

**1. Once-per-day restrictions:**
- Check "Behavior Customization" options
- "Open/Close/Shade only once per day" might be active
- These counters live in the status helper and **survive a restart** — restarting does not "unlock" a second run for today

**2. Manual override active:**
- Check if manual detection is blocking automation
- Reset manual override or wait for timeout

**3. Incomplete configuration:**
- Use the [Configuration Validator](https://hvorragend.github.io/ha-blueprints/validator/)
- Check for typos and missing parameters

**4. Entity states:**
- Verify all sensors return valid values (not "unknown" or "unavailable")
- Check sun.sun integration is enabled

**5. The cover or a window contact has no state:**
- CCA deliberately pauses while the **cover** is unavailable — without a position it cannot decide anything
- It also pauses while a **window contact** has no state *and* the window was last known to be open or tilted — see [What happens after a restart or when a sensor drops out?](#q-what-happens-after-a-restart-or-when-a-sensor-drops-out)
- Both resolve themselves as soon as the entity reports again

---

## Time & Schedule Control

### Q: What's the difference between "Early" and "Late" times?

**A:** 
**Early Time (time_up_early / time_down_early):**
- Earliest time when cover CAN move
- Movement only happens if environmental conditions are met (brightness, sun elevation)
- Example: "Open earliest at 06:00 if sun is up"

**Late Time (time_up_late / time_down_late):**
- Latest time when cover MUST move
- Guaranteed execution regardless of conditions (fallback)
- Example: "Open by 08:00 even if cloudy"

**Special Case - Identical Times (NEW in 2025.12.22):**
Set both to the same time for guaranteed execution:
```yaml
time_up_early: "07:00:00"
time_up_late: "07:00:00"   # Opens exactly at 07:00, no environmental checks
```

**Migration Guide:**
- **Fixed timing (no early trigger):** Set both Early and Late to same value
- **Flexible timing:** Keep Early before Late, enable Brightness/Sun Elevation

---

### Q: How does Calendar Integration work?

**A:** Calendar mode replaces traditional time inputs with visual, family-friendly scheduling:

**Setup:**
1. Select "Time Control Configuration" → "Use a Home Assistant calendar"
2. Choose your calendar entity
3. Configure event titles (default: "Open Cover" and "Close Cover")

**How to use:**
- Create calendar events with configured titles
- Event start time = earliest action time
- Event end time = latest action time
- Works like Early/Late time windows

**Example Schedule:**
```
Monday-Friday: "Open Cover" 06:00-20:00
Saturday-Sunday: "Open Cover" 08:00-22:00
Vacation Week: "Close Cover" all day (keeps closed)
```

**Benefits:**
- Visual planning
- Easy exceptions (holidays, vacations)
- Family-friendly (anyone can adjust)
- No automation reload needed
- Different schedule per day

---

### Q: Can I use both time inputs and calendar?

**A:** No, choose one mode:
- **Time input mode:** Traditional configuration with Early/Late times
- **Calendar mode:** Calendar-based scheduling
- **Disabled mode:** No time-based triggers (sun/brightness only)

Switching modes: Go to "Time Control Configuration" and select your preferred option.

---

### Q: How do workday sensors work?

**A:** Workday sensors enable different schedules for workdays vs. non-workdays (weekends, holidays):

**Configuration:**
- **Workday Today:** Used for opening times
- **Workday Tomorrow:** Used for closing times (optional)

**Why Workday Tomorrow?**
- Close covers earlier on Sunday if Monday is a workday
- Respects school schedules (early bed on school nights)

**Recommendation:** Use the [Workday Integration](https://www.home-assistant.io/integrations/workday/)

**Example:**
```yaml
# Monday-Friday (workday)
time_up_early: 06:00
time_up_late: 07:00

# Saturday-Sunday (non-workday)
time_up_early_non_workday: 08:00
time_up_late_non_workday: 09:00
```

---

## Position Settings

### Q: What is Position Tolerance and how should I set it?

**A:** Position Tolerance is the acceptable variance when comparing cover positions.

**Purpose:**
- Accounts for imprecise position reporting
- Prevents unnecessary movements for small differences
- Example: Target 100%, Actual 98% → Within tolerance, no movement needed

**Recommended Values:**
- **Precise covers (motors with encoders):** 2-5%
- **Standard covers:** 5-10%
- **Less precise covers:** 10-15%

**Important:** All position values must remain unique even with tolerance applied!

**Example with 5% tolerance:**
```yaml
Open Position: 100%  # Range: 95-100%
Shading Position: 25%  # Range: 20-30%
Close Position: 0%  # Range: 0-5%
# All ranges non-overlapping ✅
```

---

### Q: Why should positions be unique?

**A:** Overlapping positions cause ambiguous state detection:

**Problem scenario:**
```yaml
Ventilate Position: 30%
Close Position: 25%
Position Tolerance: 10%
# Ventilate range: 20-40%
# Close range: 15-35%
# OVERLAP at 20-35%! ❌
```

**Result:** CCA can't determine if cover is ventilating or closing!

**Solution:** Keep positions clearly separated considering tolerance:
```yaml
Ventilate Position: 30%
Close Position: 0%
Position Tolerance: 5%
# Ventilate range: 25-35%
# Close range: 0-5%
# No overlap! ✅
```

**Use the validator:** [Configuration Validator](https://hvorragend.github.io/ha-blueprints/validator/) checks for overlaps!

---

### Q: What positions should I not use?

**A:** 
**For Ventilation Position:**
- ❌ Avoid exactly 100% - Use 99% instead
- Reason: May conflict with Open Position detection
- Also note position tolerance implications

**For Shading Position:**
- Must be unique (not matching any other position)
- Must be between Open and Close positions
- Consider tolerance when choosing values

---

## Cover Types (Blinds vs. Awnings)

### Q: What's the difference between Blind and Awning mode?

**A:** 

**Blinds/Roller Shutters (Traditional):**
- 0% = Closed (fully down)
- 100% = Open (fully up)
- Shading uses lower positions (e.g., 25% = partially down)
- Logic: Higher percentage = more open

**Awnings/Sunshades (Inverted):**
- 0% = Retracted (closed/stored)
- 100% = Extended (fully out)
- Shading uses higher positions (e.g., 75% = extended for shade)
- Logic: Higher percentage = more extended

**CCA automatically adapts:** Just select your cover type, and all position logic adjusts automatically!

---

### Q: Can I use CCA for awnings?

**A:** Yes! Full awning support since version 2025.12.22:

**What's supported:**
- ✅ Inverted position logic
- ✅ Sun shading (extends for shade)
- ✅ Force functions
- ✅ Manual override detection
- ✅ Time-based control
- ✅ Calendar integration

**Not supported for awnings:**
- ❌ Ventilation mode (doesn't make sense for awnings)
- ❌ Tilt position control (awnings don't tilt)

**Configuration:**
```yaml
Cover Type: Awning / Sunshade
Open Position: 0%     # Retracted
Shading Position: 75% # Extended for shade
Close Position: 100%  # Fully extended
```

---

### Q: How do I retract my awning in the evening based on sun elevation?

**A:** Not with *Evening Closing* — closing always drives to the **Close Position**, and for an awning that means *extending* it. Enabling ☀️ Sun Elevation Control together with 🔻 Evening Closing therefore extends the awning around sunset instead of retracting it. There is no combination of the opening/closing options that maps a falling sun to the Open Position — that job belongs to the **shading end**:

**Recommended setup (pure sun-driven awning):**

1. In *What should CCA control?* enable only **🥵 Sun Protection / Shading**. Leave Morning Opening, Evening Closing and Time Control unchecked — the base state then stays "open" (= retracted) permanently, and shading is the only thing that ever extends the awning.
2. Configure the shading start conditions as usual (azimuth, elevation, brightness, …).
3. Set the **Sun Shading Elevation minimum** to your evening threshold (e.g. `10°`). Once the sun drops below it, the shading END triggers fire and the awning returns to the Open Position — retracted, purely elevation-based, no fixed time involved.

If shading ended earlier for another reason (brightness, azimuth out of range), the awning is already retracted by then — there is nothing left to do in the evening.

**Guaranteed retract, independent of everything (recommended for wind-sensitive awnings):**

A manually extended awning is protected by the manual override, so the shading end will not touch it. If the awning must be retracted below a certain elevation *no matter what*, use the **Force Open** entity with a template sensor:

```yaml
template:
  - binary_sensor:
      - name: "Awning night retract"
        state: "{{ state_attr('sun.sun', 'elevation') | float(0) < 10 }}"
```

Configure it as *Force Opening* (`auto_up_force`). Force sits at the top of the priority cascade: when the sensor turns `on`, the awning retracts — regardless of shading state or manual override — and stays retracted all night. In the morning the sensor turns `off` and (with force recovery enabled) CCA resumes normal control.

---

### Q: What if I have both blinds and awnings?

**A:** Create separate automations:
- One automation per cover (recommended anyway)
- Each automation configured with correct cover type
- Different position values per automation

---

## Sun Shading & Sun Protection

### Q: What's the difference between Sun Elevation and Sun Protection?

**A:** These are **two completely different features**:

**Sun Elevation (☀️):**
- Controls **WHEN** cover opens/closes
- Based on sunrise/sunset timing
- Think: "Follow the sun's daily cycle"
- Example: Open when sun rises, close when sun sets

**Sun Protection/Shading (🥵):**
- Controls **HOW MUCH** cover closes when sun hits window
- Based on direct sunlight hitting the window
- Think: "React to sun shining on window"
- Example: Partial close at midday to block heat

**Example of a summer day:**
```
06:00 - Sun Elevation triggers opening (sun rose)
07:00 - Time-based opening (but already open)
12:00 - Sun Protection activates (sun hits window → partial close)
18:00 - Sun Protection ends (sun moved away → opens again)
21:00 - Sun Elevation triggers closing (sun set)
```

---

### Q: How do shading start conditions work?

**A:** Since version 2025.12.22, CCA uses flexible **AND/OR logic**:

**AND Conditions (Required):**
- ALL selected conditions must be true
- If ANY fails, shading won't start
- Use for critical conditions

**OR Conditions (Optional Boosters):**
- AT LEAST ONE must be true
- Useful for redundant sensors
- Use for alternative triggers

**Example Configurations:**

**Conservative (all must be perfect):**
```
AND: Azimuth, Elevation, Brightness, Temp1, Temp2
OR: (none)
Result: Shading only when everything is perfect
```

**Flexible (sun position + temperature):**
```
AND: Azimuth, Elevation
OR: Brightness, Temp1, Temp2
Result: Sun must be in range + (bright OR warm)
```

**Aggressive (sun only, temperature optional):**
```
AND: Azimuth
OR: Elevation, Brightness, Temp1, Forecast
Result: Sun in range + at least one other condition
```

---

### Q: What conditions can I use for shading?

**A:** Available shading conditions:

1. **Sun Azimuth** - Sun's horizontal angle (e.g., 95° to 265°)
2. **Sun Elevation** - Sun's height in sky (e.g., 25° to 90°)
3. **Brightness** - Light sensor reading (e.g., > 35,000 lux)
4. **Temperature Sensor 1** - Indoor temp (e.g., > 23°C)
5. **Temperature Sensor 2** - Outdoor temp (e.g., > 28°C)
6. **Forecast Temperature** - Predicted max temp (e.g., > 30°C)
7. **Weather Conditions** - Current/forecast conditions (e.g., sunny, clear)

**Each condition can be:**
- ✅ Enabled individually
- ✅ Placed in AND or OR list
- ✅ Configured with hysteresis to prevent flickering

---

### Q: What does "Pending" status mean?

**A:** "Pending" means conditions are actively being evaluated:

**Shading Start Pending:**
- Initial conditions met
- Waiting for stable readings (waiting time)
- The brightness start condition measures the waiting time inside the trigger: the value must stay above the start threshold without interruption, a dip in between restarts the wait — the pending then executes immediately
- Periodic re-checking if configured
- Will execute when conditions remain stable

**Shading End Pending:**
- End conditions detected
- Waiting for stable readings (waiting time)
- Ensures changes aren't temporary
- Sensor-based end conditions (brightness, temperature, forecast, weather, custom sensor) measure the waiting time inside the trigger: the value must stay invalid without interruption, a recovery in between restarts the wait — the pending then executes immediately
- Will execute when conditions remain invalid

**Why pending?**
- Prevents rapid cycling from brief condition changes
- Protects motor from excessive wear
- Ensures stable weather before reacting

**Adjust if needed:**
- "Shading Start - Waiting Time" (default: 300s)
- "Shading End - Waiting Time" (default: 300s)
- "Maximum duration for retry" (timeout settings)

---

### Q: How does hysteresis work?

**A:** Hysteresis prevents rapid on/off cycling near threshold values by creating two different thresholds:

**Example with Temperature:**
```
Threshold: 25°C
Hysteresis: 2°C

Activation threshold: 25°C + 2°C = 27°C
Deactivation threshold: 25°C - 2°C = 23°C

Behavior:
- Temperature rises to 27°C → Shading starts
- Temperature drops to 26°C → Shading continues (still above 23°C)
- Temperature drops to 25°C → Shading continues (still above 23°C)
- Temperature drops to 22°C → Shading ends
```

**Benefits:**
- Prevents flickering
- Reduces motor wear
- More stable behavior
- Works with temperature, brightness, and forecast

**Recommended Values:**
- **Temperature:** 1-3°C (default: 1.5°C)
- **Brightness:** 5000-10000 lux
- **Set to 0 to disable**

---

### Q: Why isn't my sun shading working?

**A:** Common issues:

**1. Inaccurate Weather Forecast:**
- Forecast shows "cloudy" but it's actually sunny
- Solution: Don't rely solely on forecast conditions
- Test with direct sensors (brightness, temperature)

**2. Incorrect Azimuth/Elevation:**
- `shading_azimuth_start` must be < `shading_azimuth_end`
- Check your window's actual sun exposure
- Use sun position card or developer tools

**3. Waiting Time Too Long:**
- Default 300 seconds (5 minutes)
- Conditions might change before activation
- Reduce "Shading Start - Waiting Time" if needed

**4. Missing Sensors:**
- Verify all configured sensors are available
- Check for "unknown" or "unavailable" states
- `sun.sun` must be enabled

**5. Time Window:**
- Shading only works within configured time window
- Check `time_up_early` to `time_down_late` range

**6. Manual Override Active:**
- Manual changes block automation
- Reset override or wait for timeout

**Debugging:** Use [Traces](#how-to-use-traces-effectively) to see exactly why conditions aren't met!

---

### Q: Can I use only forecast-based shading without sun position?

**A:** Yes! Since version 2025.12.22, "Independent Shading via Temperature Comparison" allows this:

**Enable in "Sun Shading - Configuration":**
```yaml
☑ Independent Shading via Temperature Comparison
```

**How it works:**
- Shading starts based solely on temperature
- Ignores other conditions (brightness, sun position)
- Useful for early morning shading based on forecast

**Example:**
```
06:00 - Forecast shows 35°C max today
06:00 - Shading activates immediately (forecast > threshold)
      - Cover stays in shading position all day
      - No need to wait for sun to hit window
```

**Use cases:**
- Heat wave protection
- Energy saving (AC reduction)
- Prevent room from heating up

---

### Q: How do I configure forecast-based shading?

**A:** Two methods available:

**Method 1: Weather Entity (Recommended)**
```yaml
Forecast Weather Entity: weather.home
Forecast Source: Use the daily weather forecast service
Forecast Temperature Value: 30°C
```

**Method 2: Direct Temperature Sensor (Alternative)**
```yaml
Direct Temperature Sensor: sensor.forecast_temperature_max
Forecast Temperature Value: 30°C
```

**Priority:** Temperature sensor takes priority if both configured

**Benefits of sensors:**
- Faster updates (no API calls)
- Better performance
- Direct values

**Benefits of weather entity:**
- Can check weather conditions
- More integration options
- Standard method

---

### Q: Why do the slats keep closing in the evening after the sun has left the azimuth range?

**A:** Because the sun shading is still active. The elevation-based tilt stages (*"🥵 Sun Shading Tilt Position 1–3"*) are re-applied only while the status helper shows `"shd":1`. When the sun leaves the azimuth range but the shading does not end, the tilt keeps following the decreasing sun elevation towards sunset — so the slats close more and more.

The shading does not end in this situation when:
- "Sun Azimuth" is **not** part of your END conditions, or
- "Sun Azimuth" sits in the END **AND** group together with a condition that is still valid (e.g. temperature or brightness).

**Solution:** Put "Sun Azimuth" into the *"🌥️ Shading END - Optional Conditions (OR)"* group. The shading then ends as soon as the sun leaves the range and the tilt tracking stops with it. With *"☀️ Stay shaded: Don't open cover when sun shading ends"* enabled, the cover keeps its position and only the slats move to the *"🔼 Open Tilt Position"* — heat protection stays, the view outside is back.

**Alternative (freeze the slats):** Add a template condition to *"🥵 Additional Condition For Sun Shading Tilt"* that checks the azimuth against your range, e.g.:

```yaml
condition: template
value_template: >-
  {{ state_attr('sun.sun', 'azimuth') | float(0) > 120 and
     state_attr('sun.sun', 'azimuth') | float(0) < 250 }}
```

The tilt stages are skipped while the condition is false, so the slats keep their last angle. The shading remains logically active, so a recovery run (e.g. after a Home Assistant restart) re-applies the tilt calculated for the current elevation. Prefer the END-condition solution unless you explicitly want the slats to stay where they are.

---

### Q: Why does my cover stay in the shading position after sun shading ends?

**A:** If you use an *"🔼 Additional Condition For Opening The Cover"*, check that one first: it is probably false at that moment. Since `2026.09.29 V2` ([#698](https://github.com/hvorragend/ha-blueprints/issues/698)) this condition is checked at **every** automatic movement toward the open position, not only at the morning opening. The return to the open position after a sun shading is such a movement ([#723](https://github.com/hvorragend/ha-blueprints/issues/723)).

A typical setup: the condition is `zone.home below 1`, meant as "do not open the covers in the morning while somebody is at home". In the afternoon somebody is still at home, so the condition is still false when the shading ends.

**What CCA does at the shading end while the condition is false:**
- The shading ends internally: the status helper shows `"shd":0` and `"bas":"opn"`
- No movement is sent, the cover stays where it is

**How to recognize it:**
- With *"🪟 Log decisions on the cover"* enabled, the cover's logbook says *"sun shading is over, but the additional opening condition holds the cover"*
- In the trace of the `t_shading_end_execution` run, your condition shows up as failed in the step *"Shading end reconciliation: opening target allowed"*

If the logbook line reads *"sun shading is over, but the cover stays where it is"* instead, the opening condition is not the reason. Check *"☀️ Stay shaded: Don't open cover when sun shading ends"*, an active Manual Override with *"🥵 Block automatic sun shading during Manual Override"* selected, and ⏸️ Force Pause.

*"Independent Shading: Keep shading active while the temperature threshold is exceeded"* is a different mechanism: while that hold is active the shading does not end at all, so none of the logbook lines above appears.

**Solution:** Let the condition itself say when it applies. To hold back only the morning opening, combine it with a time condition:

```yaml
Additional Condition For Opening The Cover:
  condition: or
  conditions:
    - condition: numeric_state
      entity_id: zone.home
      below: 1
    - condition: time
      after: "10:00:00"
```

Before 10:00 the cover only opens while nobody is at home. From 10:00 on the condition is always true, so the shading end opens the cover again.

**Things to keep in mind:**
- Choose a time **after** your latest opening time (*"🔼 Time For Drive Up - Late"*). An opening trigger that fires after that time (for example a brightness or sun elevation threshold crossed late on a dark day) opens the cover as well
- The condition turning true does not move the cover by itself. A cover that was held back in the morning stays closed until the next event that leads to the open position, such as a shading end or a window being closed after ventilation
- Using `zone.home` as the **Resident Sensor** instead is not a substitute here. With *"🔼 Allow opening the cover when resident is still present"* unchecked, the shading end returns the cover to the **close** position while somebody is at home

---

## Ventilation & Contact Sensors

### Q: How does the ventilation feature work?

**A:** Ventilation mode reacts to window/door contacts:

**Tilted Window (Partial Ventilation):**
- Cover moves to "Ventilate Position"
- Allows air flow while maintaining privacy
- Optional lockout protection

**Fully Opened Window:**
- Cover proactively opens completely when the Additional Ventilation Condition permits it
- **Always has lockout protection**
- Prevents accidental closure

Here, “always protected” and “always moves up” are deliberately different. If the Additional Ventilation Condition is false, CCA records the fully opened window and blocks later closing or sun shading, but it does not send the proactive opening command.

**Window Closed:**
- Cover returns to previous state:
  - Was shading → Returns to shading
  - Was open → Returns to open
  - Was closed → Returns to closed

**Configuration:**
```yaml
Contact Sensor For Open Window: binary_sensor.window_opened
Contact Sensor For Tilted Window: binary_sensor.window_tilted
```

**Important:** Don't use the same sensor for both!

---

### Q: What is lockout protection?

**A:** Lockout protection prevents covers from closing while windows are open, avoiding:
- Locking yourself out
- Damaging window mechanisms
- Trapping cords/objects

**When it's active:**
- Window fully opened → **Always protected**
- Window tilted → Configurable per scenario

**Configurable for tilted windows:**
```yaml
Lockout Protection Options:
☑ When closing the cover
☑ When starting sun shading
☑ When sun shading ends
```

**Behavior with lockout:**
- Closing prevented → Cover stays up or moves to ventilation position
- Status saved in helper for later execution

---

### Q: Why do I need two contact sensors?

**A:** To differentiate between tilted (partial ventilation) and fully opened (full ventilation + lockout):

**Tilted sensor:**
- Detects window in tilt position
- Moves to ventilation position
- Optional lockout protection

**Opened sensor:**
- Detects fully opened window/door
- Moves to the fully open position when the Additional Ventilation Condition permits it
- **Mandatory lockout protection**

**Can't I use one sensor?**
- Not directly - binary sensors are on/off
- Three-way sensors require template conversion
- See [forum example](https://community.home-assistant.io/t/cover-control-automation-cca-a-comprehensive-and-highly-configurable-roller-blind-blueprint/680539/593)

---

### Q: Which window sensor has higher priority — opened or tilted?

**A:** `contact_window_opened` (window fully open) **always has higher priority** than `contact_window_tilted` (window tilted). If both sensors are `on` at the same time, CCA treats the window as **fully open** and acts accordingly — the cover never moves to the ventilation position in this case.

**Priority Table:**

In the tables below, **full ventilation position** means the dedicated Full Ventilation Position when configured, otherwise the Open Position.

| `contact_window_opened` | `contact_window_tilted` | CCA Behavior |
|------------------------|------------------------|--------------|
| `off` | `off` | Normal operation |
| `off` | `on` | Partial ventilation → `ventilate_position` |
| `on` | `off` | Full ventilation + lockout → full ventilation position |
| `on` | `on` | Full ventilation + lockout → full ventilation position (**opened wins!**) |

**How the priority is enforced per event:**

| Event / Trigger | Only `opened` = on | Only `tilted` = on | Both = on |
|-----------------|-------------------|-------------------|-----------|
| Contact sensor changes (`t_contact_*`) | → full ventilation position | → `ventilate_position` | → full ventilation position |
| Evening closing (`t_close_*`) | Lockout — no movement | → `ventilate_position` (if lockout for tilted disabled) | Lockout — no movement |
| Shading start (`t_shading_start_*`) | Shading blocked (lockout) | Shading blocked (if lockout for tilted enabled) | Shading blocked |
| Shading end (`t_shading_end_*`) | Lockout skip | → `ventilate_position` (if configured) | Lockout skip |
| Force disabled — recovery (`t_force_disabled_*`) | → full ventilation position | → `ventilate_position` | → full ventilation position |
| Resident leaves (`t_resident_update`) | → full ventilation position | → `ventilate_position` | → full ventilation position |
| Resident arrives (`t_resident_update`) | Helper updated only (no movement) | → `ventilate_position` (if `resident_allow_ventilation`) | Helper updated only (no movement) |

> **Note on the tilted column:** the rows above assume the default priority, where a tilted window outranks the sun shading. With **"🥵 Sun shading is more important than ventilation"** enabled (see [Ventilation Configuration](handbook/contacts#auto_ventilate_options)), an active sun shading keeps the cover at the shading position instead — in the contact handler, at shading start and in the force recovery. The `opened` column is unaffected: lockout continues to outrank ventilation and sun shading. An active Force position still has higher priority than lockout.

**Implementation details:**

CCA enforces this priority in two ways:
1. **Explicit condition check:** Sections that handle `tilted` explicitly require `contact_window_opened = off` (e.g. evening closing, shading end, contact sensor change handler).
2. **`choose` block ordering:** In sections where both window states are evaluated (e.g. resident leaving), the `opened` case is always placed **before** the `tilted` case in the `choose` block — the first matching branch wins.

**Why this matters in practice:**
- 3-position window handle sensors may briefly activate both contacts during a state transition (closed → tilted → open)
- The **Contact Trigger Delay** (default: 2 seconds) ensures both sensors have settled before CCA evaluates the final state, preventing unwanted moves to `ventilate_position` during the transition
- If a shutter unexpectedly moves to `ventilate_position` (50%) while the window is fully open, verify that `contact_window_opened` correctly reports `on` for the fully open state

---

### Q: What is "Contact Trigger Delay" and why increase it?

**A:** Contact Trigger Delay prevents race conditions when multiple sensors change simultaneously:

**The Problem:**
```
00:00.000 - Window sensor: off → on
00:00.005 - Lock sensor: off → on (5ms later)
00:00.002 - First trigger fires
00:00.005 - Second trigger blocked (mode: queued)
Result: Lockout sensor change lost! ❌
```

**The Solution (Delay = 2 seconds):**
```
00:00.000 - Window sensor: off → on
00:00.005 - Lock sensor: off → on
00:02.000 - Trigger fires with both sensors in final state
Result: All changes captured! ✅
```

**Symptoms of race conditions:**
- Cover closes despite active lockout
- "max_exceeded: warning" in logs
- Inconsistent ventilation behavior

**Recommendation:**
- Default: 2 seconds (usually sufficient)
- Multiple sensors changing together: 3-5 seconds
- Check logs for "max_exceeded" warnings

**Fixed in version 2025.12.22:** Switched to `mode: queued` for better handling

---

### Q: Can I use ventilation without lockout protection?

**A:** Yes, lockout protection is optional for tilted windows:

**Disable for tilted position:**
```yaml
Lockout Protection Options:
☐ When closing the cover (unchecked)
```

**Behavior without lockout:**
- Window tilted → Cover moves to ventilation position
- Close time arrives → Cover closes to close position (not prevented)
- Window still tilted after close → Cover stays closed

**Use case:** Small bathroom window where lockout isn't critical

**Note:** Lockout for fully opened windows is **always active** and cannot be disabled. The Additional Ventilation Condition may suppress the immediate upward movement, but not the stored open-window state or protection against later lowering.

---

## Manual Override & Detection

### Q: How does manual override detection work?

**A:** CCA detects when you manually adjust the cover (via switch, UI, voice control):

**Detection triggers:**
- Position change not caused by CCA
- Tilt change not caused by CCA
- Change occurs after "Drive Time" buffer period
- Within the "Drive Time" buffer period only a move clearly away from the position CCA is driving to counts (not while "Use custom actions only" is enabled)

**What happens:**
- Helper status set to "manual"
- The configured movement types respect your manual position
- CCA keeps its current schedule, sun-shading, window and resident decisions in the background
- When the override resets, CCA reconciles the target that is valid at that moment

**Why respect manual changes?**
- You know better than automation in the moment
- Prevents annoying override fights
- Maintains user control

---

### Q: Can I block only specific automatic movements during Manual Override?

**A:** Yes. The four selections decide which automatic movements must respect the manual position while the override is active:

**Options in "Manual Override" section:**
```yaml
Block automatic opening during Manual Override
Block automatic closing during Manual Override
Block automatic ventilation during Manual Override
Block automatic sun shading during Manual Override
```

- ☑ Selected → this movement is blocked while Manual Override is active.
- ☐ Not selected → this movement may take control; an actual CCA drive clears Manual Override.

**Example scenario:**
- You manually close a cover for privacy
- ☑ "Block automatic opening" → The scheduled opening does not move it while Manual Override is active
- ☐ "Block automatic sun shading" → Sun shading may still move it if the shading conditions become valid

CCA still tracks both decisions internally. If the scheduled opening or sun shading remains the current target when Manual Override resets, CCA reconciles that target immediately — provided **Return to Target State After Manual Override Reset** is enabled (default: disabled, the reset then only clears the override and the cover keeps its position until the next event after the reset). An intent that already ended is not replayed.

---

### Q: How do I reset manual override?

**A:** Three options:

**1. Automatic timeout (default):**
```yaml
Reset Configuration: Reset after a timeout in minutes
Number of minutes: 60 (default)
```

**2. Fixed time reset:**
```yaml
Reset Configuration: Reset at a specified time
Time to reset: 00:01:00 (resets at midnight)
```

**3. No automatic reset:**
```yaml
Reset Configuration: No timed reset for manual override
```
Manual override persists until:
- You move cover to a defined position
- You manually trigger reset action (if configured)

> **A restart does not clear it.** The override is stored in the status helper and survives restarts by design — otherwise every restart would silently hand your cover back to the automation. If you configured a timed reset, a reset that became due while Home Assistant was down is applied once it is back up — this does not depend on the 🔄 Recovery switch, because lifting an expired override does not move the cover.

---

### Q: Why does CCA still move my cover after I manually adjusted it?

**A:** Possible causes:

**1. Drive Time too short:**
- CCA thinks the manual change is its own action
- Increase Drive Time to match actual cover movement + buffer

**2. Manual override not enabled:**
- Check "Manual Override" section is configured
- Ensure helper is created and assigned

**3. Override timeout expired:**
- Default 60 minutes
- Increase timeout if needed

**4. Position within tolerance:**
- Manual position too close to automated position
- Increase Position Tolerance or choose more distinct position

**5. Force function active:**
- Force functions override manual detection
- Disable force to restore normal behavior

---

## Resident Mode

### Q: What is the resident feature?

**A:** Resident mode keeps covers closed when someone is sleeping:

**Purpose:**
- Bedroom covers stay closed while resident is asleep
- Maintains privacy and darkness for sleep
- Prevents early morning disturbance

**How it works:**
- Binary sensor (e.g., bed occupancy, motion sensor, input_boolean)
- Sensor "on" = resident present/sleeping
- Sensor "off" = resident away/awake

**Behavior:**
- **Closing:** Immediate when resident goes to sleep
- **Opening:** Respects time window and conditions when resident wakes

---

### Q: How do I configure resident mode?

**A:** 

**1. Create or select sensor:**
```yaml
# Examples:
binary_sensor.bedroom_occupied
input_boolean.guest_sleeping
binary_sensor.motion_bedroom (inverted logic)
```

**2. Configure in CCA:**
```yaml
Resident Sensor: binary_sensor.bedroom_occupied

Resident Configuration:
☑ Enable automatic opening when resident wakes up
☑ Enable automatic closing when resident goes to sleep
☑ Allow sun protection when resident is still present
☑ Allow opening the cover when resident is still present
☐ Allow ventilation when resident is still present
```

---

### Q: Why doesn't the cover open when resident wakes up?

**A:** Fixed in version 2025.12.22! Previous versions had this bug (#174).

**Current behavior (correct):**
- Resident wakes up (sensor: on → off)
- CCA evaluates:
  - ✅ Within time window? (not after `time_down_early`)
  - ✅ Environmental conditions met? (brightness, sun)
- If yes → Cover opens
- If no → Cover stays closed

**Example:**
```
Morning scenario:
07:00 - Resident wakes up
07:00 - Time window: 06:00-08:00 ✅
07:00 - Sun is up ✅
Result: Cover opens

Evening scenario:
22:00 - Resident wakes up
22:00 - Time window: closed (after 20:00) ❌
Result: Cover stays closed (correct!)
```

---

### Q: Can I still manually control covers in resident mode?

**A:** Yes! Resident mode doesn't prevent manual control:

**Manual control always works:**
- Wall switches
- Home Assistant UI
- Voice commands
- Physical buttons

**What resident mode does:**
- Prevents **automatic** opening when resident is present
- Allows **automatic** closing when resident goes to sleep
- Treats a configured arrival/departure movement as a new presence decision; that later transition may take control from an older Manual Override

**Optional override:**
```yaml
☑ Allow opening the cover when resident is still present
```
Enables automatic opening even if resident sensor is "on"

---

### Q: How do I set up CCA for a vacation (nobody home)?

**A:** There are two proven approaches — pick one, or mix them per room:

**Option 1: Vacation boolean as resident sensor (keeps covers closed)**

Vacation is, from CCA's point of view, just a very long sleep. Create one
`input_boolean.vacation_mode` and select it as the **Resident Sensor** in every
CCA automation that should stay closed:

```yaml
Resident Sensor: input_boolean.vacation_mode

Resident Configuration:
☑ Enable automatic closing when resident goes to sleep (immediate)
☑ Enable automatic opening when resident wakes up
☐ Allow opening the cover when resident is still present
☐ Allow sun protection when resident is still present
☐ Allow ventilation when resident is still present
```

**Behavior:**
- Boolean **on** → covers close immediately and stay closed; automatic opening
  is blocked as long as the boolean is on (leave the three "Allow …" options
  unchecked, otherwise you punch holes into the vacation close).
- **Force functions keep working:** a bad-weather / storm **Force Open** has the
  highest priority in the cascade and overrides the vacation close. Enable
  **"🔙 Return to Target State After Force Disable"** so the covers close again
  automatically once the force entity switches off
  (see [Force Functions](handbook/force#auto_recover_after_force)).
- Boolean **off** (back home) → the normal schedule takes over again; with
  "opening enabled" the covers open as soon as the regular time, brightness and
  sun conditions are met.

**Option 2: Additional Conditions on a vacation boolean (per-cover behavior / presence simulation)**

If all covers stay closed for two weeks, the house looks empty. With the
per-action [Additional Conditions](handbook/conditions) you can decide **per
cover** what vacation means — some stay closed, others keep the normal
morning/evening rhythm as a presence simulation:

```yaml
# Covers that must stay closed during vacation (e.g. terrace door):
Additional Condition For Opening The Cover:
  condition: state
  entity_id: input_boolean.vacation_mode
  state: 'off'

# Covers that should keep moving (e.g. living room):
# → leave the conditions empty; the normal schedule continues.
```

The inverse also works: a condition on `state: 'on'` for the **closing** side
lets a cover close during vacation that normally stays open. Unlike the global
condition, the per-action conditions only suppress that one movement — the
background state tracking stays intact (since `2026.09.29 V2`,
[#698](https://github.com/hvorragend/ha-blueprints/issues/698)).

Note for covers with **sun shading** configured: the opening condition only
withholds movements *toward the open position*. Because the internal day state
still switches to "open" at the opening time, a sun shading that starts on a
still-closed cover raises it to the shading position, and at the shading end
the cover stays there (the opening is withheld). If such a cover must not move
at all during vacation, put the same vacation condition into **🥵 Additional
Condition When Activating Sun Shading** as well — or use Option 1 (Force Close).

**Real-world example — selective vacation closing on a door cover:**

A utility-room door cover that opens at a fixed time every morning and normally
stays open all day. Only during vacation does it close in the evening — with
lockout protection so it never closes while the door is open:

```yaml
use_blueprint:
  path: hvorragend/cover_control_automation.yaml
  input:
    blind: cover.utility_room_door
    cover_status_options: cover_helper_enabled
    cover_status_helper: input_text.cover_status_utility_room_door
    auto_options:
      - auto_up_enabled
      - auto_down_enabled
      - auto_ventilate_enabled   # includes the lockout protection
      - time_control_enabled
    # Fixed schedule, no brightness/sun sensors:
    time_up_early: '07:00:00'
    time_up_late: '07:00:00'
    time_down_early: '21:45:00'
    time_down_late: '21:45:00'
    # Evening closing only runs while the vacation boolean is on:
    auto_down_condition:
      - condition: state
        entity_id: input_boolean.vacation_mode
        state: 'on'
    # Door contact → lockout: never close (and drive open) while the door is open.
    # Leave the tilted contact empty on a door — lockout only, no ventilation position.
    contact_window_opened: binary_sensor.door_contact_utility_room
```

Rest of the year the door cover opens at 07:00 and stays open; with
`input_boolean.vacation_mode` on it also closes at 21:45 every evening.
Timing note: the condition is only evaluated when the closing trigger fires —
if you switch the vacation boolean on **after** the closing time, the first
automatic close happens the next evening, so enable it before you leave (or
close that cover once by hand).

**Also worth knowing:** for a completely different vacation *configuration*
(other times, other positions), run a second CCA automation for the same cover
with its own status helper and switch between them — a vacation calendar can do
the switching for you (see
[Only run this automation while this switch is on](handbook/features#instance_active)).

---

## Force Functions & Emergency Control

### Q: What are force functions?

**A:** Force functions provide immediate manual override for emergency scenarios:

**Available force functions:**
- **Force Open** - Immediately open (e.g., fire alarm, window cleaning)
- **Force Close** - Immediately close (e.g., rain, hail protection)
- **Force Ventilation** - Move to ventilation position
- **Force Shading** - Activate shading position

**How to use:**
1. Create input_boolean or use binary sensor
2. Configure in "Force Features" section
3. Turn on input_boolean when needed
4. Cover reacts immediately
5. Turn off when emergency is over

---

### Q: How does a force function work?

**A:**

**Basic Behavior (Without Background State Tracking):**
- When a force is activated, the cover moves immediately to the target position
- All other automation logic is disabled while force is active
- When the force is deactivated, CCA remains idle until the next trigger
- You must manually reset the cover to the desired position or rely on other automations

**Advanced: Automatic Return to Target (With Background State Tracking)**
- Enable "Return to Target State After Force Disable" to automatically restore the cover
- While a force is active, CCA continues tracking what position the cover *should* be in
- When you deactivate the force, the cover automatically returns to that target position
- Example: Force-close for rain protection → Rain stops → Cover automatically returns to open or shading position

**Important Constraints:**
- Only ONE force function can be active at a time
- Force functions have the highest priority - no other automation can override them
- To stop forcing, manually deactivate the force entity
- Multiple simultaneous force activations will trigger a configuration warning

---

### Q: What is "Return to Target State After Force Disable"?

**A:** NEW in 2025.12.22! Automatic recovery after emergency:

**How it works:**
- Force function active → Cover moves to forced position
- CCA continues tracking in background: "What should cover be doing?"
- Force disabled → Cover automatically returns to target position

**Example scenario:**
```
10:00 - Normal: Cover open
12:00 - Shading active
14:00 - Heavy rain → Force Close activated
14:00 - Cover closes immediately
14:00 - Helper tracks: "Should be shading"
15:00 - Rain stops → Force Close disabled
15:00 - Cover automatically returns to shading position
18:00 - Evening close time
18:00 - Cover closes normally
```

**Configuration:**
```yaml
Return to Target State After Force Disable:
✅ Enable Automatic Return to Target State
```

**Use cases:**
- 🌧️ Rain protection
- 💨 Wind protection
- ❄️ Frost protection
- 🔥 Emergency scenarios
- 🏠 Cleaning/maintenance
- 🌡️ Extreme heat protection
- 🎬 Movie mode

---

### Q: Can multiple force functions be active simultaneously?

**A:** No! Only ONE force function can be active at a time:

**What happens with conflicts:**
- CCA checks for conflicts at runtime
- Warning logged if multiple forces active
- Last activated force wins (not recommended)

**Recommendation:**
- Use only one force at a time
- Disable previous force before activating new one
- Use automation to manage force priorities if needed

**Example automation for prioritized forces:**
```yaml
# Rain protection takes priority over wind protection
trigger:
  - platform: state
    entity_id: input_boolean.force_close_rain
    to: 'on'
action:
  - service: input_boolean.turn_off
    entity_id: input_boolean.force_open_wind
  - service: input_boolean.turn_on
    entity_id: input_boolean.force_close_rain
```

---

### Q: What is Force Pause and how is it different from a global condition?

**A:** Force Pause is a dedicated input (`force_pause`, accepts `input_boolean` or `switch`) that suspends all automatic cover movements while keeping the background state fully up to date.

**While paused (`force_pause` = on):**
- All triggers still fire and evaluate normally.
- The JSON helper is updated on every run — base state, shading, window state, resident status, etc.
- The cover does **not** move. That's the only thing blocked.

**On resume (`force_pause` = off):**
- The cover immediately drives to the correct target position based on the current `effective_state`.
- No waiting for the next scheduled trigger (which could be hours away).

**Why not just put the same entity into the global condition?**
The global condition blocks the entire action block — including helper state updates. When you re-enable automation that way, the helper is stale and the cover only catches up on the next trigger. Force Pause only blocks movement, not state tracking, so resume is instant and accurate.

**Typical use case:** A manual/automatic toggle in your dashboard. Flip it to pause during a party, cleaning, or filming; flip it back on and the cover jumps straight to where it should be.

**Note:** Force Pause is not a force *function* — it does not override state (lockout, shading, etc.), it only freezes cover movement. Regular force functions (Force Open/Close/Shade/Ventilate) continue to take the absolute highest priority when active.

---

### Q: How long can a force function stay active?

**A:** Force functions stay active until manually disabled:

**Duration:**
- No automatic timeout
- Stays active through restarts
- Must be manually turned off

**Why no timeout?**
- Emergency situations have unpredictable duration
- User must consciously end emergency state
- Prevents unexpected behavior

**Recommendation:**
- Create automation to auto-disable based on conditions:
  ```yaml
  # Example: Disable force-close when rain stops
  trigger:
    - platform: state
      entity_id: binary_sensor.rain
      to: 'off'
      for: '00:30:00'
  action:
    - service: input_boolean.turn_off
      entity_id: input_boolean.force_close_rain
  ```

---

## Cover Status Helper

### Q: What does the Cover Status Helper store?

**A:** The helper stores comprehensive state information in a highly compact JSON format to save space:

**Main Keys:**

| Key | State | Example Values | Description |
|-----|-------|----------------|-------------|
| `bas` | Base | `opn`, `cls` | The main time-based position (open or close) |
| `shd` | Shading | `0`, `1` | Shading flag (0=off, 1=active) |
| `win` | Window | `cls`, `tlt`, `opn` | Window sensor state (closed, tilted, fully open) |
| `frc` | Force | `non`, `opn`, `cls`, `shd`, `vnt` | Overriding force state (none/open/close/shade/vent) |
| `res` | Resident | `0`, `1` | Resident presence (1=present, 0=away) |
| `man` | Manual | `0`, `1` | Manual operation detected (1=active) |
| `ts` | Timestamps | Object | Dictionary of when each state was last changed |
| `v` | Version | Number | Helper schema version (current: 6) |
| `t` | Global Time | Timestamp | Last overall helper update timestamp |

**Top-level field — pending phase:**

| Field | Values | Meaning |
|-------|--------|---------|
| `pnd` | `non` / `beg` / `end` | Shading pending phase (none / start armed / end armed) |

**Timestamp sub-keys (`ts`):**

| Key | Meaning |
|-----|---------|
| `opn` | Timestamp of last automatic opening |
| `cls` | Timestamp of last automatic closing |
| `shd` | Timestamp when shading became active |
| `due` | Fire time of the armed pending (0 when `pnd == "non"`) |
| `arm` | First-arming timestamp of the current pending retry sequence (0 when `pnd == "non"`) |
| `man` | Timestamp of last manual intervention |

**Common State Scenarios:**

| Scenario | bas | shd | pnd | win | frc | man | Description |
|----------|-----|-----|-----|-----|-----|-----|-------------|
| Cover is open | opn | 0 | non | cls | non | 0 | Normal daytime state |
| Cover is closed | cls | 0 | non | cls | non | 0 | Normal nighttime state |
| Shading active | opn | 1 | non | cls | non | 0 | Sun protection engaged |
| Shading start pending | opn | 0 | beg | cls | non | 0 | Waiting for start conditions to stabilize |
| Shading end pending | opn | 1 | end | cls | non | 0 | Waiting for end conditions to stabilize |
| Window tilted (ventilation) | opn | 0 | non | tlt | non | 0 | Partial opening for air flow |
| Window fully open (lockout) | opn | 0 | non | opn | non | 0 | Lockout: prevents closing |
| Force close active | cls | 0 | non | cls | cls | 0 | Forced closed via external entity |
| Manual override | * | * | * | * | * | 1 | Physical push button used |

---

### Q: Can I view the helper contents?

**A:** Yes, in Developer Tools:

**Method 1: States Tab**
1. Go to Developer Tools → States
2. Find your helper (e.g., `input_text.cca_status_living_room`)
3. View current JSON content

**Method 2: Template Tab**
```yaml
{{ states('input_text.cca_status_living_room') }}
```

**Example content:**
```json
{
  "bas": "opn",
  "shd": 0,
  "pnd": "non",
  "win": "cls",
  "frc": "non",
  "res": 0,
  "man": 0,
  "ts": {
    "opn": 1703250600,
    "cls": 1703164200,
    "shd": 1703237000,
    "due": 0,
    "arm": 0,
    "man": 1703150600
  },
  "v": 6,
  "t": 1703250600
}
```

---

### Q: Common helper errors - How to fix?

**A:** 

**Problem: Helper length too short**
```
Error: JSON content truncated
Symptom: Automation doesn't work, helper shows incomplete data
Solution: Recreate helper with max: 254 characters
```

**Problem: Can I use 255 characters?**
```
Answer: Yes, 254 or 255 both work
CCA requires minimum 254
```

**Problem: Helper empty after creating automation**
```
Cause: Helper created with wrong length
Solution:
1. Delete and recreate helper with correct length
2. Wait for next trigger to refill
3. Or restart automation
```

**Problem: Can I share one helper between multiple covers?**
```
Answer: NO!
Each cover automation MUST have its own unique helper
Sharing breaks functionality completely
```

---

### Q: Can I manually edit the helper?

**A:** Not recommended, but possible for debugging:

**When it might be useful:**
- Clear "manual" status after testing
- Reset pending states
- Force specific state for debugging

**How to edit:**
1. Developer Tools → States
2. Find helper entity
3. Modify JSON carefully
4. Set new state

**Risks:**
- Invalid JSON breaks automation
- Inconsistent state causes unpredictable behavior
- CCA may overwrite immediately
- An edit is not an event: clearing `man` by hand does not move the cover. CCA only reconciles the current target on its own reset events (timeout, fixed time, reset position — with *Return to Target State After Manual Override Reset* enabled), so a sun shading that was blocked by the override stays recorded as active without a repeated start

**Better alternatives:**
- Use reset manual override function (enable *Return to Target State After Manual Override Reset* if the cover should move right away)
- Wait for midnight reset
- Restart automation

---

### Q: How can I visualize helper status in a dashboard?

**A:** Use the `custom:flex-table-card` to create a comprehensive multi-column status table:

**Requirements:**
- Install [flex-table-card](https://github.com/custom-cards/flex-table-card) via HACS

**Dashboard Card Configuration:**

📄 [`examples/cover-status-flex-table.yaml`](https://github.com/hvorragend/ha-blueprints/blob/main/examples/cover-status-flex-table.yaml)

**What you see:**
- **Cover**: Cover name (without "Rollo Status" prefix)
- **Status**: Current effective status with icon (🔼🔽🥵💨🚪)
- **Target**: Next intended position
- **Force**: Active force override (⚡)
- **R**: Resident present icon (👤)
- **M**: Manual mode active icon (✋)
- **Last timestamps**: For Open, Close, Shade, Window changes
- **Pending**: Scheduled shading actions (⏳)
- **Updated**: Last helper update time

**Customization:**
- Replace entity IDs with your actual helper entities
- **Adjust cover name display:**
  - Default removes "Cover Status " prefix: `modify: x.replace('Cover Status ', '')`
  - Use your own prefix: `modify: x.replace('Your Prefix ', '')`
  - First 8 characters only: `modify: x.substring(0, 8)`
  - Last 8 characters only: `modify: x.slice(-8)`
  - Full name without modification: Remove the `modify` line completely
- Adjust date/time format in `toLocaleDateString` and `toLocaleTimeString`
- Modify CSS for different styling

---

### Q: What happens after a restart or when a sensor drops out?

**A:** CCA keeps its state in the status helper, so it knows where it stood. But while Home Assistant is restarting — or while an entity CCA depends on has no state — it **cannot act**, and the events of that period are otherwise lost forever: a closing at 22:00 that fell into a restart never fires again, and sun-shading triggers only react to a *change* of their condition, not to the condition itself.

Three things happen, and it is worth keeping them apart — only the third one can move your cover.

**While something is missing, CCA waits — but only for what it truly cannot substitute:**

| Source | Behavior while it has no state |
|--------|-------------------------------|
| **Cover** | CCA pauses. Without a position it cannot decide anything, and commands to an unreachable cover fail |
| **Status helper** | CCA pauses (its stored state must not be overwritten). If the helper is *empty* rather than unavailable, CCA rewrites it with default values |
| **Window contact** | The **last known** window state applies. CCA does not assume "closed" — that could lower the cover onto an open window. So while the window was last known **open or tilted**, CCA waits and the cover holds its position |
| **Resident sensor** | The **last known** presence applies (not "nobody home") |
| **Brightness, sun, weather, calendar, workday** | CCA keeps working. These only *influence* decisions — a flaky outdoor sensor must never stop your cover from closing in the evening. Sun shading simply does not start while its sensor is missing |

**What CCA always tidies up when it comes back — whatever the catch-up setting says:**

This costs nothing and moves nothing. It only removes a status that is no longer true, so that CCA does not act on it later:

- A **sun shading left over from an earlier day** is dropped. (The nightly clean-up at 23:55 cannot have run if CCA was not running.) Without this, a days-old shading would still count as active and the next event could drive the cover into the shading position — at night, too.
- A **waiting period that can no longer run** (sun shading about to start or end) is cleared, so it does not block the next one.
- An **expired manual override** is lifted — a reset that became due while CCA was down is applied. Without this the override could never be lifted at all, because its timer can only fire once.
- **Force functions, presence and window status** are re-read from the actual entities. This also happens when the **entity of a force function** comes back after an outage of its own: CCA keeps the force function running while its entity has no status (it must not cancel it by accident), so it has to check afterwards whether the function was switched off in the meantime. Without that check the cover would stay in the force position for good.
- A **manual movement** you make right after a restart or a save is still recorded as one. CCA does not overrule it — it recalculates around it.

This also happens after you switch the automation **off and on again**, after you **save it** following a settings change (Home Assistant re-creates the automation on a save, which for CCA is the same event), and after a **cover, status helper or window contact returns from an outage**. Nothing else in Home Assistant reports any of them.

**What is caught up depends on 🔄 Catch up on what a restart or an outage swallowed** (*Automation Options* — see [Handbook](handbook/features#enable_recovery)). The setting has three values, because a Home Assistant restart and a Zigbee stick that dropped out over your closing time are not the same event:

| Setting | Outage of a device / integration | Restart, reload, or saving the automation |
|---|---|---|
| **🚫 Never** (default) | nothing is caught up | nothing is caught up |
| **🔌 Only after an outage** | caught up | **nothing is caught up** |
| **🔄 Always** | caught up | caught up |

What "caught up" means:

- A **missed opening or closing** — the schedule (or calendar) is re-evaluated against the current time and the cover is moved accordingly. Your *additional opening/closing condition* is evaluated too: a movement it deliberately suppressed was never missed, so it is not replayed
- **Sun shading** — the conditions are re-evaluated: if shading is due now it starts, if it is over it ends
- **Lockout, ventilation and privacy closing** are applied from the current window/presence state
- A **force function** switched during the outage is applied

**What you will see:**

- **When nothing is caught up:** the cover **does not move**. Whatever was missed stays missed until the next regular trigger — a closing that fell into the downtime simply does not happen. You may still see a short CCA run in the trace: that is the clean-up above. It updates the status helper and stops.
- **When something is caught up:** the cover **may move**. That is the catch-up, not a glitch. In the trace it appears as `Recovery executed`.
- **After you change a setting and save:** a save re-creates the automation, so it counts as a restart. Only **🔄 Always** moves the cover after a save; with **🔌 Only after an outage** you get the clean-up run and nothing else.

**One regular trigger is consumed after a restart or a save.** The recovery run claims the first trigger that fires within the next minute, so that CCA never acts on an outdated status. If a scheduled opening happens to fall into that minute, it is handled by the recovery (when it may catch up) or skipped (when it may not) — the next trigger runs normally again. The clean-up run itself waits until the cover and the other required sources are usable, so that minute starts when everything is back — a slow cover after a restart does not stretch the claim into the rest of the day.

**When a battery sensor stays silent:** window and presence sensors only report when something changes. After a restart of your *hub* they can be without a state for hours. That is expected — CCA continues with the last known values. Only the one case above (window last known open/tilted) makes it wait, and that resolves the moment you next move the window.

---

## Troubleshooting

### Q: How do I use traces effectively?

**A:** Traces show exactly what happened during automation execution:

**Enable more traces (optional):**
```yaml
# In automation YAML
trace:
  stored_traces: 20  # Default: 5
```

**Viewing traces:**
1. Settings → Automations & Scenes
2. Click your CCA automation
3. Select "Traces" tab
4. Choose trace from list

**What to look for:**
- **Trigger**: Which trigger fired? (see [Trigger Overview](#trigger-overview))
- **Conditions**: Which failed? (red X marks)
- **Variables**: Current values at each step
- **Actions**: Which executed? Which skipped?

**Navigation:**
- Use arrow buttons to switch between traces
- Click steps to expand details
- Check "Changed Variables" for state changes

---

### Q: How do I download and share traces?

**A:** For support requests:

**Download trace:**
1. Open trace in Traces tab
2. Click three dots (⋮) menu
3. Select "Download trace"
4. Saves as JSON file

**Share trace (forum doesn't allow JSON):**

| Service | URL | Account Required? |
|---------|-----|-------------------|
| [Pastebin](https://pastebin.com) | ✅ For "Unlisted" | Syntax highlighting |
| [GitHub Gist](https://gist.github.com) | Optional | Public or secret |
| [Hastebin](https://hastebin.com) | No | Fast & simple |
| [0bin](https://0bin.net) | No | Encrypted |

**Pastebin example:**
1. Go to https://pastebin.com
2. Paste entire JSON content
3. Set Syntax: `json`
4. Set Exposure: `Unlisted`
5. Click "Create New Paste"
6. Share the link in forum

---

### Q: Why are my numeric triggers not firing?

**A:** Understanding Home Assistant threshold concepts:

**The Threshold Rule:**
- Triggers fire when value **crosses** threshold
- Approaching threshold is NOT enough
- Must transition from one side to other

**Example:**
```
Current brightness: 50 lux
Threshold: 75 lux
Trigger: "above 75"

Changes that DON'T fire:
- 50 → 60 (still below)
- 50 → 74 (still below)
- 60 → 70 (still below)

Changes that DO fire:
- 50 → 76 (crossed threshold!)
- 74 → 76 (crossed threshold!)
```

**Common causes:**
- Sensor never crosses threshold
- Sensor value stable at threshold
- Changes happen too slowly
- Multiple automations using same sensor

**Solutions:**
- Check sensor history in Developer Tools
- Adjust threshold closer to typical values
- Use wider threshold range (Early vs. Late times)
- Enable "for" duration if sensor fluctuates

---

### Q: Why isn't my cover moving during the time window?

**A:** Check these common issues:

**1. Environmental conditions not met:**
```yaml
# You configured:
time_up_early: 06:00
time_up_late: 08:00
Brightness: Enabled (threshold: 10000 lux)

# Current situation:
Time: 07:00 ✅
Brightness: 8000 lux ❌

Result: Cover won't move until 08:00 (late time)
```

**Solution:** Disable brightness/sun elevation for guaranteed time-based movement, OR adjust thresholds

**2. Identical Early and Late times (NEW behavior):**
```yaml
time_up_early: 07:00
time_up_late: 07:00

Result: Opens exactly at 07:00, ignores environmental conditions
```

**3. Resident sensor blocking:**
```yaml
Resident sensor: on (sleeping)
Resident Configuration: Opening NOT enabled

Result: Cover won't open automatically
```

**4. Manual override active:**
- Check helper status for "manual": true
- Reset override or wait for timeout

**5. Once-per-day restriction:**
- Cover already opened today
- Check "Behavior Customization" settings

---

### Q: How do I validate my configuration?

**A:** Use the online validator BEFORE deploying:

**🔗 [CCA Configuration Validator](https://hvorragend.github.io/ha-blueprints/validator/)**

**What it checks:**
- ✅ Parameter names and typos (with suggestions!)
- ⚠️ Deprecated parameters (with migration guide)
- 📊 Position values (blind vs. awning logic)
- 🌞 Shading condition configuration
- ⏰ Time ordering
- 📅 Calendar setup
- ℹ️ Missing parameters using defaults

**How to use:**
1. Export your automation as YAML
2. Copy entire YAML OR just the `input:` section
3. Paste into validator
4. Review results
5. Fix issues before deploying

**Benefits:**
- Instant feedback (no waiting for automation run)
- Privacy-friendly (client-side processing)
- Works offline after initial load
- Catches issues early

---

### Q: What information should I provide when requesting support?

**A:** For efficient support, include:

**Essential:**
- 🧾 **Automation YAML** (exported from HA)
- 📷 **Trace file** (especially failed runs) - [How to share](#how-do-i-download-and-share-traces)
- ✅ **Expected behavior** vs. ❌ **Actual result**
- 📝 **Steps to reproduce**

**Helpful:**
- CCA version number
- Home Assistant version
- Cover type and integration
- Relevant sensor states at time of issue

**Tips:**
- ✅ **One issue per post** - easier to track and resolve
- ✅ **Be specific** - "doesn't work" → "cover doesn't close at 22:00"
- ✅ **Include context** - recent changes, when it stopped working
- ❌ **Don't summarize** - multiple problems in one post is hard to debug

**Template:**
```markdown
**Issue:** Cover doesn't close at configured evening time

**Expected:** Cover closes at 22:00
**Actual:** Cover stays open

**Configuration:**
- CCA Version: 2026.01.25
- HA Version: 2024.10.0
- Cover: cover.living_room_blind (Shelly integration)

**YAML:** [Link to Pastebin]
**Trace:** [Link to Pastebin]

**Recent changes:** Updated CCA from 2025.08.15 yesterday
```

---

## Advanced Features

### Q: How does the state hierarchy work?

**A:** CCA uses a **7-layer state hierarchy** where higher layers override lower layers. This ensures that critical functions (like window protection) always take priority over convenience features (like schedules).

**State Hierarchy (Priority Order):**

```
┌─────────────────────────────────────────────────────────────────┐
│  Layer 1: FORCE                                                 │
│  ├─ force != "none" → return force state                        │
│  ├─ Examples: Rain protection, wind protection, frost           │
│  └─ Variable: state_force                                       │
├─────────────────────────────────────────────────────────────────┤
│  Layer 2: LOCKOUT                                               │
│  ├─ window == "open" → return "lock" (100% open)                │
│  ├─ Purpose: Prevent closing on open windows                    │
│  └─ Variable: state_window == "open"                            │
├─────────────────────────────────────────────────────────────────┤
│  Layer 3: BASE=OPEN                                             │
│  ├─ base == "open" AND no shading/privacy/restriction → "open"  │
│  ├─ Purpose: When the schedule says open, opening wins —        │
│  │           a fully open cover gives maximum airflow when      │
│  │           the window is tilted                               │
│  └─ Variable: state_base == "open" + allow_open                 │
├─────────────────────────────────────────────────────────────────┤
│  Layer 4: VENTILATION (floor)                                   │
│  ├─ window == "tilted" AND allow_ventilate AND base would       │
│  │  close/shade/privacy-close → return "vent"                   │
│  ├─ Purpose: Floor that keeps the cover at vent position when   │
│  │           anything below would lower it further              │
│  └─ Variable: state_window == "tilted" + resident_allow_vent    │
├─────────────────────────────────────────────────────────────────┤
│  Layer 5: PRIVACY                                               │
│  ├─ resident == 1 AND closing_trigger → return "close"          │
│  ├─ Purpose: Privacy / darkness when resident is sleeping       │
│  └─ Variable: state_resident + resident_closing_enabled         │
├─────────────────────────────────────────────────────────────────┤
│  Layer 6: SHADING                                               │
│  ├─ shade == true AND allow_shade → return "shade"              │
│  ├─ Purpose: Sun protection during hot periods                  │
│  └─ Variable: state_shade + resident_allow_shading              │
├─────────────────────────────────────────────────────────────────┤
│  Layer 7: BASE=CLOSE                                            │
│  ├─ return base ("close")                                       │
│  ├─ Purpose: Time-based schedule (evening)                      │
│  └─ Variable: state_base                                        │
└─────────────────────────────────────────────────────────────────┘
```

**Decision Flow:**

```
                              ┌─────────────────┐
                              │   1. FORCE      │
                              │  (emergency)    │
                              └────────┬────────┘
                                       │ force = "none"
                    ┌──────────────────┴──────────────────┐
                    ▼                                      │
          ┌─────────────────┐                              │
          │  window="open"  │──────────────────────────────┤
          │   2. LOCKOUT    │  → 100% open (protect)       │
          └────────┬────────┘                              │
                   │ window != "open"                      │
                   ▼                                       │
          ┌─────────────────┐                              │
          │   base="open"   │                              │
          │ AND no shading  │──────────────────────────────┤
          │ AND allow_open  │                              │
          │ 3. BASE=OPEN    │  → 100% open                 │
          └────────┬────────┘                              │
                   │ base would close/shade/privacy        │
                   ▼                                       │
          ┌─────────────────┐                              │
          │window="tilted"  │──────────────────────────────┤
          │ AND allow_vent  │                              │
          │ 4. VENTILATION  │  → 30% open (floor)          │
          └────────┬────────┘                              │
                   │ window = "closed" / vent blocked      │
                   ▼                                       │
          ┌─────────────────┐                              │
          │  resident==1    │──────────────────────────────┤
          │AND closing_trig │                              │
          │   5. PRIVACY    │  → 100% closed (privacy)     │
          └────────┬────────┘                              │
                   │ no resident / trigger disabled        │
                   ▼                                       │
          ┌─────────────────┐                              │
          │shade=true AND   │──────────────────────────────┤
          │  allow_shade    │                              │
          │   6. SHADING    │  → 25% closed (shade)        │
          └────────┬────────┘                              │
                   │ shade = false / shade blocked         │
                   ▼                                       │
          ┌─────────────────┐                              │
          │  7. BASE=CLOSE  │◄─────────────────────────────┘
          │                 │  → Scheduled close position
          └─────────────────┘
```

**Examples:**

| Scenario | Layer Active | Result | Reason |
|----------|-------------|---------|---------|
| Heavy rain | Layer 1 (Force) | Close completely | Emergency protection |
| Window fully open | Layer 2 (Lockout) | Stay 100% open | Prevent damage |
| Window tilted, daytime (base=open) | Layer 3 (Base=Open) | Move to 100% | Open beats vent — more airflow |
| Window tilted at night (base=close) | Layer 4 (Ventilation) | Move to 30% | Vent floor over close |
| Window tilted during shading hours | Layer 4 (Ventilation) | Move to 30% | Vent floor over shade |
| Window tilted, resident sleeping, vent blocked | Layer 5 (Privacy) | Close completely | Privacy overrides ventilation |
| Resident sleeping | Layer 5 (Privacy) | Close completely | Privacy / darkness |
| Hot summer, resident absent, window closed | Layer 6 (Shading) | Move to 25% | Sun protection |
| Normal evening, window closed | Layer 7 (Base=Close) | Close | Time schedule |
| Window open + rain | Layer 1 (Force) | Close completely | Force overrides lockout! |

**Key Points:**
- ✅ Higher layers **always override** lower layers
- ✅ Each layer is **independent** and can be checked separately
- ✅ Resident presence is a **first-class layer** (Layer 5: PRIVACY)
- ✅ `allow_ventilate`, `allow_shade`, `allow_open` gate their respective layers directly
- ✅ Manual overrides are tracked separately and respected
- ✅ Force functions (Layer 1) can override even window protection

**Technical Details (State Machine v6 variables):**
- `effective_state`: Computed final state via priority cascade (open/close/shade/vent/lock/force-*)
- `state_force`: Current force state from helper ("none", "open", "close", "shade", "vent")
- `state_window`: Window sensor state from helper ("closed", "tilted", "open")
- `state_resident`: Boolean flag for resident presence (from helper `res` field)
- `state_shade`: Boolean flag for active shading (from helper `shd` field)
- `state_base`: Time-based ground state ("open" or "close", from helper `bas` field)
- `state_manual`: Boolean flag for active manual override (from helper `man` field)

---

### Q: What is Dynamic Sun Elevation?

**A:** Automatically adapts sun elevation thresholds to seasons:

**The Problem:**
- Fixed thresholds don't work year-round
- Winter: Sun stays lower → opens too late
- Summer: Sun stays higher → opens too early

**The Solution:**
- Template sensors with sinusoidal interpolation
- Automatically adjusts throughout year
- Smooth transitions

**Benefits:**
- ✅ No DST adjustments needed
- ✅ Year-round optimization
- ✅ Opens/closes at consistent solar times
- ✅ Set once, works forever

**Setup Guide:**
📚 [Dynamic Sun Elevation Guide](https://hvorragend.github.io/ha-blueprints/DYNAMIC_SUN_ELEVATION)

---

### Q: What are the "Additional Conditions" used for?

**A:** Dynamic control based on external factors:

**Use cases:**

**Vacation Mode:**
```yaml
Additional Condition For Opening:
  condition: state
  entity_id: input_boolean.vacation_mode
  state: 'off'

Result: No automatic opening during vacation (the day state still advances,
        so a cover opened by hand is treated as open; sun shading keeps its
        own condition — see the vacation entry above)
```

**Party Mode:**
```yaml
Additional Condition For Closing:
  condition: state
  entity_id: input_boolean.party_mode
  state: 'off'

Result: Covers don't close during party
```

**Maintenance Mode:**
```yaml
Additional Condition (Global):
  condition: state
  entity_id: input_boolean.maintenance_mode
  state: 'off'

Result: All automation disabled during maintenance
```

**Season-based shading:**
```yaml
Additional Condition For Shading:
  condition: template
  value_template: "{{ now().month in [6, 7, 8] }}"

Result: Shading only in summer months
```

---

### Q: Can I customize cover movement commands?

**A:** Yes! "Additional Actions" allow custom behavior:

**Available hooks:**
- Before/After Opening
- Before/After Closing
- Before/After Ventilation
- Before/After Shading Start
- Before/After Shading End
- After Manual Change
- After Override Reset

**Use cases:**

**Example 1: Notifications**
```yaml
Additional Actions After Opening:
  - service: notify.mobile_app
    data:
      message: "Living room cover opened"
```

**Example 2: Scene activation**
```yaml
Additional Actions After Closing:
  - service: scene.turn_on
    target:
      entity_id: scene.evening_lights
```

**Example 3: Custom devices**
```yaml
Additional Actions Before Shading:
  - service: light.turn_on
    target:
      entity_id: light.window_plants
    data:
      brightness: 255
```

---

### Q: What is "Prevent Default Cover Actions"?

**A:** Disables CCA's built-in cover commands:

**When to use:**
- Custom cover integration requires special commands
- Shelly devices need combined position+tilt scripts
- Homematic devices need custom service calls
- Testing the automation's decision flow without built-in cover services (CCA still records custom dispatches)

**Configuration:**
```yaml
Behavior Customization:
☑ Use custom actions only

Additional Actions After Opening:
  - service: script.my_custom_cover_open
    data:
      entity_id: cover.living_room
```

In this mode the matching **after-action is the movement command**, not merely a notification after a movement. Configure one for every movement type CCA may request. Once CCA reaches that custom-action pipeline after its delay, tolerance and ownership checks, it records a dispatched movement and may clear Manual Override; it cannot verify whether your script actually moved the device. An empty or no-op after-action can therefore leave the physical cover unchanged while CCA records the dispatch.

**Examples:**

**Shelly combined position+tilt:**
```yaml
Additional Actions After Shading:
  - service: script.cover_position_tilt
    data:
      entity_id: cover.living_room
      position: 25
      tilt: 20
```

**Homematic combined positioning:**
```yaml
Additional Actions After Shading:
  - service: homematicip_local.set_cover_combined_position
    data:
      entity_id: cover.living_room
      position: 25
      tilt_position: 20
```

---

### Q: How does "Wait Until Idle" tilt mode work?

**A:** NEW in 2025.12.22! For Z-Wave and timing-sensitive devices:

**The Problem:**
- Some devices block tilt commands during movement
- Fixed delay doesn't work reliably
- Tilt commands get ignored

**The Solution:**
- Monitors cover state
- Waits until cover reports "open" or "closed"
- Then sends tilt command
- Timeout protection (default: 30s)

**Configuration:**
```yaml
Tilt Wait Mode: Wait Until Idle (Z-Wave devices)
Tilt Wait Timeout: 30 seconds
```

**Benefits:**
- ✅ Reliable tilt without delay guessing
- ✅ Works with Shelly Qubino Wave Shutter
- ✅ Fully backward compatible
- ✅ Timeout with warning if stuck

**When to use:**
- Tilt positions unreliable with fixed delay
- Z-Wave covers
- Devices that ignore tilt during movement
- Testing shows intermittent tilt failures

---

### Q: What are the "Behavior Customization" options?

**A:** Fine-tune automation behavior:

**Position Management:**
```yaml
☑ Don't raise cover when closing for the evening
```
Prevents opening if cover is already lower than close position

```yaml
☑ Keep shading position during evening close
```
If shading, don't lower further when closing time arrives

**Feature Control:**
```yaml
☑ Stay shaded: Don't open cover when sun shading ends
```
Keeps cover in shading position instead of opening

```yaml
☑ Keep closed: Don't open cover when ventilation ends
```
Useful for bedrooms - stays closed after ventilation

**Frequency Limits:**
```yaml
☑ Open cover only once per day
☑ Close cover only once per day
☑ Shade cover only once per day
```
Prevents repeated actions, useful during testing/debugging

**Hardware Compatibility:**
```yaml
☑ Use custom actions only
```
Disables default cover commands for custom integrations

---

## Support & Debugging

### Q: Trigger overview - What do the trigger IDs mean?

**A:** 

| Trigger ID | Function | Description |
|------------|----------|-------------|
| `t_open_1` - `t_open_2` | Cover Opening | Time-based (early/late time reached) |
| `t_open_4` - `t_open_5` | Cover Opening | Condition-based (brightness / sun elevation) |
| `t_close_1` - `t_close_2` | Cover Closing | Time-based (early/late time reached) |
| `t_close_4` - `t_close_5` | Cover Closing | Condition-based (brightness / sun elevation) |
| `t_resident_update` | Resident | Resident sensor changed (arriving or leaving) |
| `t_calendar_event_start` | Calendar Event Start | Calendar event becomes active |
| `t_calendar_event_end` | Calendar Event End | Calendar event ends |
| `t_contact_tilted_changed` | Ventilation - Tilted | Window tilted sensor change |
| `t_contact_opened_changed` | Ventilation - Opened | Window opened sensor change |
| `t_shading_start_pending_1` - `_7` | Shading Pending | Checks azimuth/elevation, brightness, temp1/2, weather, forecast |
| `t_shading_start_execution` | Shading Executed | Pending time elapsed, conditions met |
| `t_shading_tilt_1` - `_4` | Shading Tilt | Elevation-based tilt adjustment |
| `t_shading_end_pending_1` - `_8` | Shading End Pending | End conditions detected (sensor triggers only fire after the end waiting time has held without interruption) |
| `t_shading_end_execution` | Shading End Executed | End pending time elapsed |
| `t_shading_reset` | Shading Reset | Midnight reset of shading status |
| `t_manual_position` | Manual Position Detection | Position changed manually |
| `t_manual_tilt` | Manual Tilt Detection | Tilt changed manually |
| `t_reset_fixedtime` | Reset Override - Fixed Time | Manual override reset at configured time |
| `t_reset_timeout` | Reset Override - Timeout | Manual override timeout expired |
| `t_force_enabled_*` | Force Enabled | Force function activated |
| `t_force_disabled_*` | Force Disabled | Force function deactivated |

**Debugging tips:**
- Look for triggers that SHOULD have fired but didn't
- Check conditions (red X = failed)
- `t_manual_*` triggers are rarely the issue - look at trigger before it
- Multiple traces of same trigger = good for comparison

---

### Q: Where can I get help?

**A:** Multiple support channels:

**Community Forum:**
- 💬 [CCA Discussion Thread](https://community.home-assistant.io/t/cover-control-automation-cca-a-comprehensive-and-highly-configurable-roller-blind-blueprint/680539)
- Search existing posts first
- Post new questions with proper information
- Community members help each other

**GitHub:**
- 🐛 [Report Bugs](https://github.com/hvorragend/ha-blueprints/issues)
- ✨ [Feature Requests](https://github.com/hvorragend/ha-blueprints/issues)
- 📖 [Documentation](https://github.com/hvorragend/ha-blueprints)
- Check existing issues before creating new ones

**Documentation:**
- 📚 [Dynamic Sun Elevation Guide](https://hvorragend.github.io/ha-blueprints/DYNAMIC_SUN_ELEVATION)
- 📊 [Time Control Visualization](https://hvorragend.github.io/ha-blueprints/TIME_CONTROL_VISUALIZATION)
- 📋 [Full Changelog](https://hvorragend.github.io/ha-blueprints/CHANGELOG)

**Tools:**
- � [Configuration Validator](https://hvorragend.github.io/ha-blueprints/validator/)
- 🔍 [Trace Analyzer](https://hvorragend.github.io/ha-blueprints/trace-analyzer/) - Debug automation execution

---

### Q: How can I support the project?

**A:** Several ways to help:

**Financial Support:**
- 🙏 [PayPal Donation](https://www.paypal.com/donate/?hosted_button_id=NQE5MFJXAA8BQ)
- ☕ [Buy Me a Coffee](https://buymeacoffee.com/herr.vorragend)

**Community Contributions:**
- ⭐ Star the project on GitHub
- 📝 Improve documentation
- 🐛 Report bugs with detailed information
- 💡 Suggest features
- 🤝 Help others in forum
- 📢 Share CCA with others

**Testing:**
- 🧪 Test beta versions
- 📊 Provide feedback on new features
- 🔍 Report edge cases

---

## ✅ Troubleshooting Checklist

Before posting for support, verify these essential points:

- [ ] Cover has `current_position` attribute (or alternative source configured)
- [ ] Helper has minimum 254 characters length
- [ ] Sun entity (`sun.sun`) is enabled and working
- [ ] All required sensors are available and returning valid values
- [ ] Time values are in correct order (early < late for same action)
- [ ] Position values follow hierarchy rules (considering tolerance)
- [ ] Resident sensor (if used) is binary (on/off or true/false only)
- [ ] No multiple force functions active simultaneously
- [ ] Calendar events (if used) have correct titles
- [ ] Home Assistant is version 2025.4.0 or higher
- [ ] Checked the [online validator](https://hvorragend.github.io/ha-blueprints/validator/) for configuration errors
- [ ] No typos in entity IDs or sensor names

---

## 🎓 Understanding Cover Types Details

### Blinds / Roller Shutters (Standard)

**Position Logic:**
- **0% = Fully Closed** (down)
- **100% = Fully Open** (up)
- **Intermediate positions** = Partially open

**Position Hierarchy:**
```
100% (Open)
  ↓
25% (Shading)
  ↓
30% (Ventilate)
  ↓
0% (Close)
```

**Example Configuration:**
```yaml
Cover Type: Blind / Roller Shutter
Open Position: 100%
Shading Position: 25%
Ventilate Position: 30%
Close Position: 0%
Position Tolerance: 5%
```

**Real-World Examples:**
- Roller shutters (Somfy, Shelly, Z-Wave)
- Vertical blinds
- Horizontal blinds with up/down movement
- Most integrated covers use this logic

---

### Awnings / Sunshades (Inverted)

**Position Logic:**
- **0% = Fully Retracted** (closed/stored)
- **100% = Fully Extended** (open/deployed)
- **Intermediate positions** = Partially extended

**Position Hierarchy:**
```
100% (Close)
  ↓
75% (Shading)
  ↓
0% (Open)
```

**Example Configuration:**
```yaml
Cover Type: Awning / Sunshade
Open Position: 0%
Shading Position: 75%
Close Position: 100%
```

**Real-World Examples:**
- Retractable awnings
- External sunshades
- Motorized outdoor blinds
- Terrace covers

**How CCA Adapts:**
The blueprint automatically:
- ✅ Inverts comparison logic (> becomes <)
- ✅ Adjusts position hierarchies
- ✅ Reverses open/close direction
- ✅ Makes everything transparent to end user

You simply set positions intuitively and CCA handles the rest!

---

## 📊 Complete Trigger Overview & Reference

All triggers available in CCA and their purposes:

### Time-Based Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_open_1` | Opening | Early opening time reached |
| `t_open_2` | Opening | Late opening time reached (guaranteed if conditions didn't trigger early) |
| `t_close_1` | Closing | Early closing time reached |
| `t_close_2` | Closing | Late closing time reached (guaranteed if conditions didn't trigger early) |

### Condition-Based Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_open_4` | Opening | Brightness above threshold maintained for configured duration |
| `t_open_5` | Opening | Sun elevation above threshold maintained for configured duration |
| `t_close_4` | Closing | Brightness below threshold maintained for configured duration |
| `t_close_5` | Closing | Sun elevation below threshold maintained for configured duration |

### Resident-Based Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_resident_update` | Resident | Resident sensor changed state — handles both arriving and leaving |

### Calendar Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_calendar_event_start` | Calendar | Calendar event becomes active (cover configured action starts) |
| `t_calendar_event_end` | Calendar | Calendar event ends (cover configured action ends) |

### Ventilation/Contact Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_contact_tilted_changed` | Ventilation | Window/door tilted state changed |
| `t_contact_opened_changed` | Ventilation | Window/door fully opened state changed |

### Shading Start Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_shading_start_pending_1` | Shading | Sun azimuth/elevation entered shading range |
| `t_shading_start_pending_2` | Shading | Brightness exceeded shading threshold |
| `t_shading_start_pending_3` | Shading | Temperature Sensor 1 exceeded threshold |
| `t_shading_start_pending_4` | Shading | Temperature Sensor 2 exceeded threshold |
| `t_shading_start_pending_5` | Shading | Weather condition matched |
| `t_shading_start_pending_6` | Shading | Forecast temperature sensor value changed |
| `t_shading_start_pending_7` | Shading | Pre-opening forecast check (triggered ~1h before opening time) |
| `t_shading_start_execution` | Shading | Start pending time elapsed + conditions confirmed → execute shading |

### Shading Tilt Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_shading_tilt_1` | Shading | Sun elevation < tilt threshold 1 |
| `t_shading_tilt_2` | Shading | Sun elevation < tilt threshold 2 |
| `t_shading_tilt_3` | Shading | Sun elevation < tilt threshold 3 |
| `t_shading_tilt_4` | Shading | Sun elevation < tilt threshold 4 |

### Shading End Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_shading_end_pending_1` | Shading | Temperature Sensor 1 dropped below threshold |
| `t_shading_end_pending_2` | Shading | Temperature Sensor 2 dropped below threshold |
| `t_shading_end_pending_3` | Shading | Brightness dropped below shading threshold |
| `t_shading_end_pending_4` | Shading | Weather condition no longer met |
| `t_shading_end_pending_5` | Shading | Sun position left shading range (azimuth/elevation) |
| `t_shading_end_pending_6` | Shading | Forecast temperature sensor value changed (end condition) |
| `t_shading_end_execution` | Shading | End pending time elapsed + conditions confirmed → end shading |
| `t_shading_reset` | Shading | Midnight reset of daily shading counter |

### Manual Override Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_manual_position` | Manual | Manual cover position change detected |
| `t_manual_tilt` | Manual | Manual tilt position change detected |

### Override Reset Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_reset_fixedtime` | Override Reset | Manual override timeout reset at configured time (midnight or specified time) |
| `t_reset_timeout` | Override Reset | Manual override timeout expired (duration-based) |

### Force Function Triggers

| Trigger ID | Category | Description |
|------------|----------|-------------|
| `t_force_enabled_open` | Force | Force-Open activated |
| `t_force_enabled_close` | Force | Force-Close activated |
| `t_force_enabled_shade` | Force | Force-Shade activated |
| `t_force_enabled_ventilate` | Force | Force-Ventilate activated |
| `t_force_disabled_open` | Force | Force-Open deactivated → return to target |
| `t_force_disabled_close` | Force | Force-Close deactivated → return to target |
| `t_force_disabled_shade` | Force | Force-Shade deactivated → return to target |
| `t_force_disabled_ventilate` | Force | Force-Ventilate deactivated → return to target |

### Debugging with Trigger Overview

**What to look for:**
- ✅ **Did the right trigger fire?** Check trigger list for expected action
- ✅ **Did unexpected triggers fire?** May explain unwanted behavior
- ✅ **Is a trigger missing?** Check conditions in automation trace
- ✅ **Trigger fired but no action?** Problem is in conditions/actions, not trigger

**Example debugging:**
```
Problem: "Covers don't open at 07:00"

Check trace:
- ❌ t_open_1 didn't fire
- ❌ t_open_2 didn't fire
- ❌ t_open_4 didn't fire
- ❌ t_open_5 didn't fire

Likely causes: Manual override active OR time values incorrect
```

---

## Advanced Features

### Q: What are the possible state transitions?

**A:** CCA uses a **priority-based state machine** where the cover can be in one of 6 states. Each transition is handled by a specific action branch:

| From ↓ \ To → | OPEN | CLOSE | SHADE | VENT | LOCK | FORCE |
|----------------|------|-------|-------|------|------|-------|
| **OPEN** | – | Branch 1 | Branch 2 | Branch 5 | Branch 5 | Branch 7 |
| **CLOSE** | Branch 0 | – | Branch 2* | Branch 5 | Branch 5 | Branch 7 |
| **SHADE** | Branch 4 | Branch 1 | – | Branch 5 | Branch 5 | Branch 7 |
| **VENT** | Branch 5 | Branch 5 | Branch 5 | – | Branch 5 | Branch 7 |
| **LOCK** | Branch 5 | – ⚠️ | Branch 5 | Branch 5 | – | Branch 7 |
| **FORCE** | Branch 8 | Branch 8 | Branch 8 | Branch 8 | – | Branch 7 |

**Legend:**
- `*` = Branch 2 saves shading intent when the cover is closed (base state preserved, no movement)
- `⚠️` = LOCK → CLOSE has no direct transition. The window must first be closed (LOCK → VENT/OPEN → CLOSE)

**Branch Overview:**

| Branch | Name | Primary Trigger |
|--------|------|----------------|
| 0 | Opening | `t_open_*` |
| 1 | Closing | `t_close_*` |
| 2 | Shading Start | `t_shading_start_pending_*`, `t_shading_start_execution` |
| 3 | Shading Tilt | `t_shading_tilt_*` |
| 4 | Shading End | `t_shading_end_pending_*`, `t_shading_end_execution` |
| 5 | Contact Sensor | `t_contact_*` |
| 6 | Resident Update | `t_resident_update` |
| 7 | Force Functions | `t_force_enabled_*` |
| 8 | Return After Force | `t_force_disabled_*` |
| 9 | Manual Detection | `t_manual_*` |
| 10 | Reset Override | `t_reset_*` |
| 11 | Midnight Reset | `t_shading_reset` |

**Priority Cascade (highest first):**
1. **FORCE** → `force != "none"` → Force position
2. **LOCK** → `window == "open"` → Open position (lockout protection)
3. **BASE=OPEN** → `base == "open"` AND no shading/privacy/restriction → Open position
4. **VENT** → `window == "tilted"` AND base would close/shade/privacy → Ventilate position (floor)
5. **PRIVACY** → `resident == 1` AND closing trigger → Close position
6. **SHADE** → `shade == 1` → Shading position
7. **BASE=CLOSE** → `base == "close"` → Close position

> A tilted window expresses ventilation intent — and a fully open cover gives maximum airflow.
> So when the schedule says "open" and nothing else lowers the cover, opening wins over the
> tilted-vent floor. VENT acts as a *floor* only when the cover would otherwise close, shade,
> or privacy-close.

---

### Q: How does the Shading Pending Mechanism work?

**A:** CCA uses a **two-phase approach** to ensure stable conditions before activating or ending sun shading:

```
Trigger → Pending (timestamp set) → Execution Trigger → Re-evaluation → Start/Retry/Abort
```

**Phase 1 - Pending (Condition Detection):**
1. A shading start/end condition trigger fires (brightness, temperature, sun position, etc.)
2. CCA arms the pending in the JSON helper by setting `pnd` to `"beg"` (start) or `"end"` (end), writing the fire time into `ts.due` and the retry anchor into `ts.arm`
3. The fire time = `now() + waiting_time` (configurable delay)
4. No cover movement happens yet

**Phase 2 - Execution (Verification & Action):**
1. When `now()` reaches `ts.due`, the **execution trigger** fires
2. CCA **re-evaluates all shading conditions** at this point
3. Three possible outcomes:

| Outcome | Conditions still met? | Timeout reached? | Action |
|---------|----------------------|-------------------|--------|
| ✅ **Execute** | Yes | – | Start/end shading, clear pending timestamp |
| 🔄 **Retry** | No | No | Set new pending timestamp, wait again |
| ❌ **Abort** | No | Yes | Clear pending timestamp, no action |

**Why this approach?**
- Prevents flickering from brief condition changes (passing cloud, temporary shade)
- Protects motors from excessive wear
- Ensures stable weather before reacting
- Configurable via "Waiting Time" and "Maximum duration for retry"

---

## 📚 Additional Resources

**Official Documentation:**
- [GitHub Repository](https://github.com/hvorragend/ha-blueprints)
- [Full Changelog](https://hvorragend.github.io/ha-blueprints/CHANGELOG)
- [Dynamic Sun Elevation Guide](https://hvorragend.github.io/ha-blueprints/DYNAMIC_SUN_ELEVATION)
- [Time Control Visualization](https://hvorragend.github.io/ha-blueprints/TIME_CONTROL_VISUALIZATION)

**Tools:**
- [Configuration Validator](https://hvorragend.github.io/ha-blueprints/validator/)

**Community:**
- [Forum Discussion Thread](https://community.home-assistant.io/t/cover-control-automation-cca-a-comprehensive-and-highly-configurable-roller-blind-blueprint/680539)
- [GitHub Issues](https://github.com/hvorragend/ha-blueprints/issues)
{% endraw %}
