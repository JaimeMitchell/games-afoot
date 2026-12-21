const ARRIVAL_METERS = 7.62; // 25 ft
const CONFIRM_METERS = 15.24; // 50 ft
const DRIFT_CONFIRM_METERS = 22.86; // 75 ft
const POOR_ACCURACY_METERS = 12.19; // approximately 40 ft

export function stopProximity(distance, accuracy, hasLiveFix) {
    const valid = hasLiveFix && Number.isFinite(distance) && distance >= 0;
    const isNear = valid && distance <= ARRIVAL_METERS;
    const poorAccuracy = Number.isFinite(accuracy) && accuracy > POOR_ACCURACY_METERS;
    const limit = poorAccuracy ? DRIFT_CONFIRM_METERS : CONFIRM_METERS;
    return { isNear, isInGpsFallback: valid && !isNear && distance <= limit };
}
